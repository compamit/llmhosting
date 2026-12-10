import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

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
    return proposal_version(str(brief), [dict(row) for row in rows[:MAX_REFERENCES]], reviews,
                            len(rows) > MAX_REFERENCES)
