import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from statistics import mean
from uuid import UUID

from sqlalchemy import text


@dataclass(frozen=True)
class Metric:
    field: str
    label: str
    units: str
    minimum: Decimal
    maximum: Decimal
    integer: bool = False


def metric(field, label, units, minimum, maximum, integer=False):
    return Metric(field, label, units, Decimal(str(minimum)), Decimal(str(maximum)), integer)


METRICS = {
    alias: definition
    for aliases, definition in [
        (("active users",), metric("active_users", "Active users in observation window", "users", 1, 100_000_000, True)),
        (("turns per user", "turns per active user"), metric("turns_per_user", "Turns per active user", "turns/user/window", .0001, 100_000)),
        (("model calls per turn", "calls per turn"), metric("calls_per_turn", "Model calls per turn", "calls/turn", .0001, 1000)),
        (("observation window", "observation window seconds", "interval seconds"), metric("interval_seconds", "Observation window", "seconds", 1, 31_536_000, True)),
        (("mean service time", "service time seconds"), metric("service_seconds", "Mean service time", "seconds", .0001, 86_400)),
        (("semantic cache hit rate", "semantic cache hit fraction"), metric("cache_hit_rate", "Semantic cache hit fraction", "fraction", 0, .999999)),
        (("burst multiplier",), metric("burst_multiplier", "Burst multiplier", "×", 1, 1000)),
        (("system tokens",), metric("system_tokens", "System tokens", "tokens", 0, 10_000_000, True)),
        (("user tokens", "user input tokens"), metric("user_tokens", "User input tokens", "tokens", 1, 10_000_000, True)),
        (("tool tokens", "tool and schema tokens"), metric("tool_tokens", "Tool and schema tokens", "tokens", 0, 10_000_000, True)),
        (("history tokens", "conversation history tokens"), metric("history_tokens", "Conversation history tokens", "tokens", 0, 10_000_000, True)),
        (("retrieved context tokens", "retrieval tokens"), metric("retrieval_tokens", "Retrieved context tokens", "tokens", 0, 10_000_000, True)),
        (("generation tokens", "generation reserve tokens", "output tokens"), metric("generation_tokens", "Generation reserve tokens", "tokens", 1, 10_000_000, True)),
    ]
    for alias in aliases
}
NUMBER = re.compile(r"(?i)^([0-9]{1,12}(?:,[0-9]{3})*(?:\.[0-9]{1,9})?)\s*([a-z/%× ]*)$")
SCENARIOS = ("low", "expected", "peak")
MAX_REFERENCES = 500


def metric_name(raw: str):
    value = " ".join(re.sub(r"[_-]", " ", raw.lower()).split())
    for scenario in SCENARIOS:
        if value.startswith(f"{scenario} "):
            return scenario, value[len(scenario) + 1:]
        if value.endswith(f" {scenario}"):
            return scenario, value[:-len(scenario) - 1]
    return "expected", value


def parsed_value(label: str, raw, definition: Metric):
    match = NUMBER.fullmatch(str(raw).strip())
    if not match:
        return None
    count, unit = match.groups()
    unit = unit.strip().lower()
    try:
        value = Decimal(count.replace(",", ""))
    except InvalidOperation:
        return None
    if definition.units == "seconds":
        factors = {"s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
                   "min": 60, "minute": 60, "minutes": 60, "h": 3600, "hour": 3600,
                   "hours": 3600, "ms": Decimal(".001")}
        if not unit and label.endswith("seconds"):
            unit = "seconds"
        if unit not in factors:
            return None
        value *= factors[unit]
    elif definition.units == "fraction":
        if unit in ("%", "percent"):
            value /= 100
        elif unit not in ("", "fraction") or (not unit and "fraction" not in label):
            return None
    else:
        valid_units = {
            "users": ("", "user", "users"),
            "turns/user/window": ("", "turn", "turns", "turns/user"),
            "calls/turn": ("", "call", "calls", "calls/turn"),
            "tokens": ("", "token", "tokens"),
            "×": ("", "x", "×"),
        }
        if unit not in valid_units[definition.units]:
            return None
    if not definition.minimum <= value <= definition.maximum or (
        definition.integer and value != value.to_integral_value()
    ):
        return None
    return int(value) if definition.integer else float(value)


def candidates(value):
    if isinstance(value, list) and len(value) in (2, 3) and isinstance(value[0], str):
        if value[1] is not None:
            yield value[0], " ".join(str(item) for item in value[1:] if item is not None)
    elif isinstance(value, str):
        for line in value.splitlines():
            pair = re.match(r"^\s*[-*]?\s*([\w ()/%-]{2,80})\s*[:=]\s*(\S.*?)\s*$", line)
            if pair:
                yield pair.groups()


def proposal_version(brief: str, sources: list[dict], reviews: dict, source_cap: bool = False):
    groups = defaultdict(lambda: defaultdict(list))
    labels = {}
    documents = [(brief, {
        "kind": "brief", "file_name": "Solution brief", "locator": {"section": "Desired solution"},
        "status": "user_input", "reference_id": None,
    })]
    for source in sources:
        reference_id = str(source["id"])
        review = reviews.get(reference_id, {})
        status = review.get("status", "extracted")
        raw = source["extracted_claim"].get("value")
        value = review.get("value", raw)
        # Keep the source metric label when the reviewer replaced a row with a scalar value.
        if status == "user_overridden" and isinstance(value, str) and not list(candidates(value)):
            original = list(candidates(raw))
            if len(original) == 1:
                value = [original[0][0], value]
        documents.append((value, {
            "kind": "artifact", "file_name": source["file_name"], "locator": source["locator"],
            "status": status, "reference_id": reference_id, "artifact_id": str(source["artifact_id"]),
        }))
    for document, source in documents:
        for label, raw_value in candidates(document):
            scenario, key = metric_name(label)
            definition = METRICS.get(key)
            if definition is None:
                continue
            value = parsed_value(key, raw_value, definition)
            if value is None:
                continue
            path = f"{scenario}.{definition.field}"
            labels[path] = definition
            evidence = {**source, "excerpt": f"{label}: {raw_value}"[:500]}
            if evidence not in groups[path][value]:
                groups[path][value].append(evidence)
    fields = []
    for path, values in sorted(groups.items()):
        definition = labels[path]
        options = []
        for value, evidence in sorted(values.items()):
            ranked = sorted(evidence, key=lambda item: (item["status"] == "extracted", item["reference_id"] or ""))
            selected = ranked[:5]
            identifier = hashlib.sha256(json.dumps([path, value, selected], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            options.append({
                "id": identifier, "path": path, "value": value, "sources": selected,
                "status": "inferred" if all(item["status"] == "extracted" for item in selected) else "source_backed",
            })
        fields.append({
            "path": path, "label": definition.label, "units": definition.units, "options": options,
            "reason": "Conflicting source values require a choice" if len(options) > 1 else (
                "Explicit scenario and unit match" if path.split(".")[0] != "expected" else
                "Mapped to Expected unless another demand scenario is named"
            ),
        })
    capabilities = {
        "Retrieval / RAG": r"\b(rag|knowledge base|retrieve|retrieval|grounded answers?)\b",
        "Summarization": r"\b(summari[sz]\w*|summary|summaries)\b",
        "Tool calling": r"\b(tool calling|function calling|call APIs?|orchestrat\w* tools?)\b",
        "Code assistance": r"\b(code generation|code assistant|code review|generate code|unit tests?)\b",
        "Document or image analysis": r"\b(ocr|image analysis|scan(?:ned)? documents?|multimodal)\b",
        "Multilingual": r"\b(multilingual|translation|translate|bilingual)\b",
    }
    return {
        "fields": fields,
        "capabilities": [name for name, pattern in capabilities.items() if re.search(pattern, brief, re.I)],
        "missing_expected": [
            label for key, label in (("active_users", "Active users"), ("interval_seconds", "Observation window"),
                                    ("turns_per_user", "Turns per active user"), ("user_tokens", "User input tokens"),
                                    ("generation_tokens", "Generation reserve tokens"))
            if f"expected.{key}" not in groups
        ],
        "source_review_limited": source_cap,
    }


async def collect_proposal(db, workspace_id, state, version_id):
    reviews = state.get("step2", {}).get("reviews", {})
    # Narrow the scan to supported metric labels. Reviewed references are always considered.
    patterns = [alias.split()[0].lower() for alias in METRICS]
    pattern = r"\m(" + "|".join(sorted(set(patterns))) + r")\M"
    rows = (await db.execute(
        text("""SELECT r.id, r.artifact_id, a.file_name, r.locator, r.extracted_claim
                FROM evidence_references r JOIN evidence_artifacts a
                   ON a.id = r.artifact_id AND a.workspace_id = r.workspace_id
                JOIN version_evidence ve ON ve.workspace_id = r.workspace_id AND ve.artifact_id = r.artifact_id
                WHERE r.workspace_id = :wid AND ve.version_id = :ver AND
                  (translate(r.extracted_quote, '_-', '  ') ~* :pattern
                   OR r.id::text = ANY(CAST(:reviewed AS text[])))
                ORDER BY (r.id::text = ANY(CAST(:reviewed AS text[]))) DESC,
                         r.created_at DESC, r.source_order NULLS LAST, r.id LIMIT :limit"""),
        {"wid": workspace_id, "ver": version_id, "pattern": pattern, "reviewed": list(reviews), "limit": MAX_REFERENCES + 1},
    )).mappings().all()
    brief = state.get("step1", {}).get("desired_solution", {}).get("value", "")
    proposal = proposal_version(str(brief), [dict(row) for row in rows[:MAX_REFERENCES]], reviews,
                                len(rows) > MAX_REFERENCES)
    graph = await db.scalar(text("""
        SELECT s.graph FROM okf_snapshots s JOIN assessment_versions v
          ON v.workspace_id = s.workspace_id AND v.id = s.version_id AND s.revision = v.evidence_revision
        WHERE s.workspace_id = :wid AND s.version_id = :ver
    """), {"wid": workspace_id, "ver": version_id})
    if graph:
        await add_workbook_drivers(db, workspace_id, version_id, proposal, graph)
        await add_scope_guidance(db, workspace_id, version_id, proposal, graph)
        proposal["observed_workloads"] = await observed_workloads(db, workspace_id, version_id, graph)
    return proposal


async def observed_workloads(db, workspace_id, version_id, graph):
    windows = {"hour": (3_600, "one hour"), "day": (86_400, "24 elapsed hours"),
               "week": (604_800, "seven calendar days"), "month": (2_592_000, "30 calendar days")}
    grouped = defaultdict(list)
    nodes = [node for node in graph["nodes"] if node["attributes"].get("path", "").startswith("demand.")
             or node["attributes"].get("path") == "expected.monthly_ticket_volume"]
    concept = {node["id"]: node for node in graph["nodes"]}
    assignments = defaultdict(list)
    bases = defaultdict(set)
    for edge in graph["edges"]:
        if edge["kind"] in {"HAS_OBSERVATION", "SUGGESTED_OBSERVATION"}:
            for ref in edge["source_ref_ids"]:
                assignments[edge["target"], ref].append(edge["source"])
        elif edge["kind"] == "USES_TIME_BASIS":
            for ref in edge["source_ref_ids"]:
                bases[edge["source"], ref].add(edge["target"])
    refs = {ref for node in nodes for ref in node["source_ref_ids"]}
    refs.update(ref for ids in bases.values() for identifier in ids for ref in concept[identifier]["source_ref_ids"])
    citations = await artifact_citations(db, workspace_id, version_id,
                                        refs)
    for node in nodes:
        attrs = node["attributes"]
        for ref in node["source_ref_ids"]:
            if source := citations.get(ref):
                locator = source["locator"]
                scope = locator.get("sheet") or (f"Page {locator.get('page', '')} table {locator['table']}" if "table" in locator else "")
                key = (node["id"], ref)
                for workload_id in assignments.get(key, [""]):
                    for basis_id in sorted(bases.get(key, {""})):
                        grouped[attrs["unit"], source["artifact_id"], scope, workload_id, basis_id].append((attrs, source))
    options = []
    for (unit, artifact_id, scope, workload_id, basis_id), items in sorted(grouped.items())[:30]:
        _, period = unit.split("/", 1)
        if period not in windows:
            continue
        window, window_basis = windows[period]
        time_node = concept.get(basis_id)
        if time_node:
            if time_node["attributes"]["basis"] == "conflicting":
                continue
            window, window_basis = time_node["attributes"]["seconds"], time_node["title"]
        window_sources = [citations[ref] for ref in (time_node or {}).get("source_ref_ids", []) if ref in citations]
        low = min(attrs["range_low"] for attrs, _ in items)
        high = max(attrs["range_high"] for attrs, _ in items)
        if high <= 0:
            continue
        # Demand cases use a positive count. Leave zero-volume observations in
        # the evidence graph and require a separate inactive scenario for them.
        if low <= 0:
            continue
        sources = {}
        for attrs, source in sorted(items, key=lambda item: min(abs(item[0]["range_low"] - low),
                                                                abs(item[0]["range_high"] - high))):
            locator = source["locator"]
            if cells := attrs.get("cells"):
                locator = {**locator, "cell": ", ".join(cells)}
            sources.setdefault(source["reference_id"], {**source, "locator": locator})
        evidence = list(sources.values())[:8]
        bundle_id = hashlib.sha256(json.dumps([unit, artifact_id, scope, workload_id, basis_id, low, high,
                                               list(sources)], sort_keys=True).encode()).hexdigest()
        fields = []
        for scenario, amount in zip(SCENARIOS, (low, (low + high) / 2, high), strict=True):
            for field, label, units, value in (
                ("observed_work_units", "Observed business volume", unit, amount),
                ("interval_seconds", "Observation window", "seconds", window),
            ):
                path = f"{scenario}.{field}"
                identifier = hashlib.sha256(f"{bundle_id}:{path}:{value}".encode()).hexdigest()
                fields.append({"path": path, "label": label, "units": units, "options": [
                    {"id": identifier, "path": path, "value": value,
                     "sources": (window_sources or evidence) if field == "interval_seconds" else evidence,
                     "basis": window_basis if field == "interval_seconds" else "Reported business volume",
                     "workload_id": workload_id or None, "workload": concept.get(workload_id, {}).get("title"),
                     "time_basis_id": basis_id or None, "status": "inferred"},
                ]})
        options.append({"id": bundle_id, "unit": unit, "low": low, "high": high, "window_basis": window_basis,
                        "file_name": evidence[0]["file_name"], "scope": scope,
                        "workload": concept.get(workload_id, {}).get("title"), "fields": fields})
    return options


def workbook_driver_candidates(graph):
    """Use month-aligned counts. Leave unknown headcount and token sizes unresolved."""
    series = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
    source_ids = defaultdict(set)
    scope_refs = set()
    for node in graph["nodes"]:
        attrs = node.get("attributes", {})
        if node["kind"] == "ServiceEngagement" and attrs.get("scope"):
            scope_refs.update(node["source_ref_ids"])
        key, period = attrs.get("series"), attrs.get("period")
        metric = attrs.get("metric")
        value = attrs.get("value")
        if key and period and metric in {"monthly_intake_volume", "support_active_users"} and isinstance(value, int):
            series[key][metric][period].add(value)
            source_ids[key].update(node["source_ref_ids"])
    for key, metrics in sorted(series.items()):
        volumes, population = metrics["monthly_intake_volume"], metrics["support_active_users"]
        if not volumes or any(len(values) != 1 for values in volumes.values()):
            continue
        fields = {"interval seconds": 22 * 8 * 3600}
        if set(volumes) <= set(population) and all(len(population[month]) == 1 for month in volumes):
            agents = round(mean(next(iter(population[month])) for month in volumes))
            if 1 <= agents <= 100_000_000:
                fields["active users"] = agents
                turns = round(mean(next(iter(counts)) for counts in volumes.values()) / agents, 6)
                if 0 < turns <= 100_000:
                    fields["turns per user"] = turns
        if any(counts for counts in volumes.values()):
            yield fields, sorted(source_ids[key])[:8], sorted(scope_refs)[:4]


async def artifact_citations(db, workspace_id, version_id, references):
    if not references:
        return {}
    rows = (await db.execute(text("""
        SELECT r.id, r.artifact_id, a.file_name, r.locator, r.extracted_quote
        FROM evidence_references r JOIN evidence_artifacts a
          ON a.workspace_id = r.workspace_id AND a.id = r.artifact_id
        JOIN version_evidence v ON v.workspace_id = r.workspace_id AND v.artifact_id = r.artifact_id
        WHERE v.workspace_id = :wid AND v.version_id = :ver AND r.id = ANY(CAST(:ids AS uuid[]))
    """), {"wid": workspace_id, "ver": version_id, "ids": [UUID(ref) for ref in references]})).mappings()
    return {str(row["id"]): {"kind": "artifact", "file_name": row["file_name"], "locator": row["locator"],
                              "status": "extracted", "reference_id": str(row["id"]), "artifact_id": str(row["artifact_id"]),
                              "excerpt": (row["extracted_quote"] or "")[:500]} for row in rows}


async def add_scope_guidance(db, workspace_id, version_id, proposal, graph):
    scopes = {node["attributes"]["scope"]: node["source_ref_ids"] for node in graph["nodes"]
              if node["kind"] == "ServiceEngagement" and node.get("attributes", {}).get("scope")}
    operating = {key for key in scopes if key in {"app_support", "infra_support", "customer_copilot"}}
    if not operating:
        return
    references = {ref for key in operating for ref in scopes[key]}
    citations = await artifact_citations(db, workspace_id, version_id, references)
    sources = [citations[key] for key in sorted(citations)[:4]]
    if not sources:
        return
    existing = {field["path"] for field in proposal["fields"]}
    for alias, value, rationale in (
        ("calls per turn", 1, "Start with one model call for each simple support request. Measure extra calls from tools and retries."),
        ("retrieval tokens", 1200, "Start with about 1,200 tokens of retrieved support material and measure real search results."),
        ("user input tokens", 256, "Use 256 input tokens as a starting point for short support requests. Replace with measured prompts."),
    ):
        definition = METRICS[alias]
        path = f"expected.{definition.field}"
        if path in existing:
            continue
        identifier = hashlib.sha256(json.dumps([path, value, sources], sort_keys=True).encode()).hexdigest()
        proposal["fields"].append({"path": path, "label": definition.label, "units": definition.units,
                                   "reason": rationale, "options": [{"id": identifier, "path": path, "value": value,
                                   "sources": sources, "status": "inferred_planning_default"}]})


async def add_workbook_drivers(db, workspace_id, version_id, proposal, graph):
    candidates = list(workbook_driver_candidates(graph))
    references = {ref for _, primary, context in candidates for ref in [*primary, *context]}
    sources = await artifact_citations(db, workspace_id, version_id, references)
    explicit_paths = {item["path"] for item in proposal["fields"]}
    explicit_users = {option["value"] for field in proposal["fields"] if field["path"] == "expected.active_users"
                      for option in field["options"]}
    derived = {}
    for values, primary, context in candidates:
        evidence = [sources[ref] for ref in [*primary, *context] if ref in sources]
        if not evidence:
            continue
        for alias, value in values.items():
            if alias == "turns per user" and explicit_users and explicit_users != {values["active users"]}:
                continue
            definition = METRICS[alias]
            path = f"expected.{definition.field}"
            if path in explicit_paths:
                continue
            reason = {
                "interval_seconds": "Planning assumption of 22 working days at 8 hours per day.",
                "active_users": "Average reported support headcount for months with ticket data. Confirm active user coverage.",
                "turns_per_user": "Average monthly tickets divided by matching support headcount, assuming one workflow turn per ticket.",
            }[definition.field]
            field = derived.setdefault(path, {"path": path, "label": definition.label, "units": definition.units,
                                              "options": [], "reason": reason})
            key = hashlib.sha256(json.dumps([path, value, evidence], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            if not any(option["id"] == key for option in field["options"]):
                field["options"].append({"id": key, "path": path, "value": value, "sources": evidence, "status": "inferred"})
    proposal["fields"].extend(derived.values())
    resolved = {label for path, label in (("expected.active_users", "Active users"),
                ("expected.interval_seconds", "Observation window"), ("expected.turns_per_user", "Turns per active user"))
                if path in derived}
    proposal["missing_expected"] = [label for label in proposal["missing_expected"] if label not in resolved]
