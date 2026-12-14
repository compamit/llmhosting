from datetime import datetime, timezone
from math import ceil

from app.assessment.estate import calculate_estate
from app.assessment.models import CASE_ORDER, AssessmentInput, BenchmarkImport, DemandCase, PriceImport


GIB = 1024**3
DEPLOYMENT_FIELDS = ("model_id", "runtime", "precision", "sku", "provider", "region")


def demand(case: DemandCase) -> dict:
    turn_count = (case.observed_work_units * case.turns_per_work_unit if case.observed_work_units is not None
                  else case.active_users * case.turns_per_user)
    turns = turn_count / case.interval_seconds
    calls = turns * case.calls_per_turn * (1 - case.cache_hit_rate)
    burst_calls = calls * case.burst_multiplier
    service_seconds = ((case.observed_ttft_ms + (case.generation_tokens - 1) * case.observed_tpot_ms) / 1000
                       if case.observed_ttft_ms is not None and case.observed_tpot_ms is not None
                       else case.service_seconds)
    input_tokens = sum((case.system_tokens, case.user_tokens, case.tool_tokens,
                        case.history_tokens, case.retrieval_tokens))
    return {
        "name": case.name, "turns_per_second": turns, "calls_per_second": calls,
        "burst_calls_per_second": burst_calls,
        "mean_in_flight": calls * service_seconds,
        "burst_mean_in_flight": burst_calls * service_seconds,
        "burst_in_flight": ceil(burst_calls * service_seconds),
        "input_tokens": input_tokens, "output_tokens": case.generation_tokens,
        "uncached_input_tokens": input_tokens * (1 - (case.prompt_cache_read_fraction + case.prompt_cache_write_fraction)),
        "cache_read_tokens": input_tokens * case.prompt_cache_read_fraction,
        "cache_write_tokens": input_tokens * case.prompt_cache_write_fraction,
        "context_tokens": input_tokens + case.generation_tokens,
        "requests_per_minute": ceil(burst_calls * 60),
        "tokens_per_minute": ceil(burst_calls * (input_tokens + case.generation_tokens) * 60),
    }


def cache_bytes_per_token(config: AssessmentInput) -> int:
    if config.attention_type == "mla" and config.attention_layers and config.d_kv_latent and config.d_rope:
        return config.attention_layers * (config.d_kv_latent + config.d_rope) * config.kv_element_bytes
    if config.attention_type != "mla" and config.attention_layers and config.kv_heads and config.head_dimension:
        return 2 * config.attention_layers * config.kv_heads * config.head_dimension * config.kv_element_bytes
    return config.kv_bytes_per_token


def api_token_cost(profile: dict, rates: AssessmentInput | PriceImport) -> float | None:
    meters = (
        (profile.get("uncached_input_tokens", profile["input_tokens"]), rates.input_usd_per_million),
        (profile["output_tokens"], rates.output_usd_per_million),
        (profile.get("cache_read_tokens", 0), rates.cache_read_usd_per_million),
        (profile.get("cache_write_tokens", 0), rates.cache_write_usd_per_million),
    )
    if any(tokens > 0 and rate is None for tokens, rate in meters):
        return None
    return sum(tokens * rate for tokens, rate in meters if rate is not None) / 1e6


def calculate(config: AssessmentInput, price: PriceImport | None = None) -> dict:
    profiles = sorted((demand(case) for case in config.cases), key=lambda d: CASE_ORDER.index(d["name"]))
    if [case["burst_calls_per_second"] for case in profiles] != sorted(case["burst_calls_per_second"] for case in profiles):
        raise ValueError("Low, expected, and peak traffic must be in ascending order")
    if max(case["context_tokens"] for case in profiles) > config.model_context:
        raise ValueError("Input context and generation reserve exceed the model context limit")

    unit_capacity = config.estimated_calls_per_replica_second
    kv_bytes = cache_bytes_per_token(config)
    weights_gib = config.parameters_b * 1e9 * config.weight_bits / 8 / GIB
    for case in profiles:
        active = max(1, ceil(case["burst_calls_per_second"] / unit_capacity))
        if config.sequence_slots_per_replica is not None:
            active = max(active, ceil(case["burst_in_flight"] / config.sequence_slots_per_replica))
        planned = active + config.failover_replicas
        result = {"active_replicas": active, "planned_replicas": planned,
                  "estimated_capacity_calls_per_second": active * unit_capacity}
        if config.mode == "managed_api":
            result.update(gpus_per_replica=0, total_gpus=0)
        else:
            per_replica_context = ceil(case["burst_in_flight"] / active) * case["context_tokens"]
            kv_gib = per_replica_context * kv_bytes / GIB
            needed = kv_gib + weights_gib + config.runtime_gib
            count = next((n for n in (1, 2, 4, 8)
                          if needed <= n * config.gpu_memory_gib * (1 - config.headroom_fraction)), None)
            if count is None:
                raise ValueError(f"{case['name']} case exceeds the capacity of eight GPUs per replica")
            result.update(
                gpus_per_replica=count, total_gpus=count * planned,
                weights_gib=round(weights_gib, 3), kv_cache_gib=round(kv_gib, 3),
                runtime_gib=config.runtime_gib, usable_vram_gib=round(count * config.gpu_memory_gib * (1 - config.headroom_fraction), 3),
                kv_bytes_per_token=kv_bytes, concurrent_sequences_per_replica=ceil(case["burst_in_flight"] / active),
                planned_host_vcpu=ceil(case["burst_calls_per_second"] * config.cpu_seconds_per_call / 0.7),
                planned_host_ram_gib=round(planned * config.ram_gib_per_replica, 3),
            )
        case["infrastructure"] = result

    # All scenarios evaluate the same peak-provisioned deployment.
    sizing = {
        key: max(case["infrastructure"][key] for case in profiles)
        for key in ("active_replicas", "planned_replicas", "gpus_per_replica")
    }
    sizing["total_gpus"] = sizing["planned_replicas"] * sizing["gpus_per_replica"]
    if config.mode != "managed_api":
        count = sizing["gpus_per_replica"]
        usable = count * config.gpu_memory_gib * (1 - config.headroom_fraction)
        active_params = (config.active_params_b or config.parameters_b) * 1e9
        for case in profiles:
            infra = case["infrastructure"]
            token_memory = case["context_tokens"] * kv_bytes / GIB
            infra["usable_vram_gib"] = round(usable, 3)
            infra["memory_sequence_slots"] = max(0, int((usable - weights_gib - config.runtime_gib) / token_memory)) if token_memory else None
            if config.gpu_bandwidth_gbps is not None and config.bandwidth_efficiency is not None:
                bandwidth = config.gpu_bandwidth_gbps * 1e9 * count * config.bandwidth_efficiency
                active_weight_bytes = active_params * config.weight_bits / 8
                infra["decode_weight_bandwidth_tps"] = round(bandwidth / active_weight_bytes, 2)
            if config.gpu_prefill_tflops is not None and config.compute_efficiency is not None:
                compute = config.gpu_prefill_tflops * 1e12 * count * config.compute_efficiency
                ttft = 1000 * 2 * active_params * case["input_tokens"] / compute
                infra["prefill_compute_ms"] = round(ttft, 3)
                infra["compute_bottleneck"] = ttft > config.ttft_slo_ms
    billing_unit = price.gpus_per_billing_unit if price else 1
    sizing["billed_gpus"] = (
        ceil(sizing["gpus_per_replica"] / billing_unit) * billing_unit * sizing["planned_replicas"]
    )
    fixed = sum(component.monthly_usd * component.quantity for component in config.components)
    for case in profiles:
        turns_monthly = case["turns_per_second"] * config.active_hours_per_month * 3600
        calls_monthly = case["calls_per_second"] * config.active_hours_per_month * 3600
        rates = price or config
        compute = None
        if config.mode == "managed_api":
            unit_cost = api_token_cost(case, rates)
            if unit_cost is not None:
                compute = calls_monthly * unit_cost
        elif price and price.one_year_reservation_usd_per_vm is not None:
            compute = sizing["billed_gpus"] / billing_unit * price.one_year_reservation_usd_per_vm / 12
        elif rates.gpu_usd_per_hour is not None:
            compute = sizing["billed_gpus"] * config.gpu_billed_hours_per_month * rates.gpu_usd_per_hour
        case["monthly_successful_tasks"] = turns_monthly * config.task_success_rate
        case["monthly_usd"] = None if compute is None else round(compute + fixed, 2)
        case["cost_per_successful_task"] = None if compute is None else round(
            (compute + fixed) / case["monthly_successful_tasks"], 6,
        )
        if compute is not None:
            cumulative = config.one_time_usd
            series = []
            for month in range(1, 37):
                progress = 1 if config.ramp_months == 1 else min(1, (month - 1) / (config.ramp_months - 1))
                adoption = config.month_one_adoption + (1 - config.month_one_adoption) * progress
                # Keep fixed capacity paid during rollout. Only token-metered compute grows with demand.
                cumulative += fixed + (compute * adoption if config.mode == "managed_api" else compute)
                series.append(round(cumulative, 2))
            case["cumulative_usd"] = series
    prices = [case["monthly_usd"] for case in profiles if case["monthly_usd"] is not None]
    return {
        "cases": profiles, "sizing": sizing, "components": [item.model_dump() for item in config.components],
        "monthly_cost_range_usd": [min(prices), max(prices)] if prices else None,
        "basis": "estimated",
        "price_basis": "snapshot" if price else "planning_input",
        **({"estate": calculate_estate(config.estate, demand, GIB)} if config.estate else {}),
        "assumptions": [
            "Demand cases are scenario bounds. Peak concurrency is arrival rate × service time, rounded up.",
            "All cost cases use peak-provisioned capacity. Whole VM billing is rounded up per replica where applicable.",
            "Managed API capacity uses planning units. Provider quotas and billed token tiers need confirmation.",
            "GPU compute and bandwidth estimates exclude scheduling, attention overhead, and interconnect time. Calibrate against measurements.",
        ],
    }


def compare_deployment_tracks(config: AssessmentInput, regional_api: dict | None, private_model: dict) -> dict:
    """Evaluate alternatives using the same demand and explicitly provisional deployment inputs."""
    regional_api = regional_api or {}

    def rate(name, current):
        value = regional_api.get(name, current)
        return float(value) if value is not None else None

    configured_api = config.mode == "managed_api" and config.input_usd_per_million is not None and config.output_usd_per_million is not None
    api = config.model_copy(update={
        "mode": "managed_api",
        "model_id": config.model_id if configured_api else regional_api.get("model_id", "Regional model API"),
        "input_usd_per_million": config.input_usd_per_million if configured_api else rate("usd_input_per_million", None),
        "output_usd_per_million": config.output_usd_per_million if configured_api else rate("usd_output_per_million", None),
        "cache_read_usd_per_million": config.cache_read_usd_per_million if configured_api else rate("usd_cache_read_per_million", None),
        "cache_write_usd_per_million": config.cache_write_usd_per_million if configured_api else rate("usd_cache_write_per_million", None),
        "model_context": config.model_context if configured_api else regional_api.get("context_tokens", config.model_context),
    })
    fallback = config.mode == "managed_api"
    private = config.model_copy(update={
        "mode": "self_hosted",
        **({"active_params_b": None, "gpu_bandwidth_gbps": None, "gpu_prefill_tflops": None} if fallback else {}),
        **(private_model if fallback else {}),
    })

    def scaled(track, fraction):
        return track.model_copy(update={"cases": [
            case.model_copy(update={"calls_per_turn": case.calls_per_turn * fraction}) for case in track.cases
        ], "components": [], "one_time_usd": 0, "estate": None})

    def option(code, title, legs, dependencies):
        try:
            results = [calculate(scaled(track, fraction)) for track, fraction in legs]
        except ValueError as error:
            return {"id": code, "title": title, "blocker": str(error), "dependencies": dependencies}
        costs = [result["monthly_cost_range_usd"] for result in results]
        fixed = sum(component.quantity * component.monthly_usd for component in config.components)
        totals = [round(fixed + sum(cost[i] for cost in costs), 2) for i in range(2)] if all(costs) else None
        series = [next(case for case in result["cases"] if case["name"] == "expected").get("cumulative_usd") for result in results]
        annual = round(config.one_time_usd + fixed * 12 + sum(value[11] for value in series), 2) if all(series) else None
        return {"id": code, "title": title, "dependencies": dependencies, "monthly_cost_range_usd": totals,
                "annual_expected_usd": annual, "gpus": sum(result["sizing"]["total_gpus"] for result in results),
                "legs": [{"model": track.model_id, "fraction": fraction, "mode": track.mode,
                          "replicas": result["sizing"]["planned_replicas"],
                          "peak_rpm": result["cases"][-1]["requests_per_minute"]}
                         for (track, fraction), result in zip(legs, results, strict=True)]}

    fraction = config.private_request_fraction
    options = [
        option("regional", "Regional managed API", [(api, 1)],
               ["Confirm regional endpoint, data eligibility, quota and rates."]),
        option("hybrid", "Private inference + regional API", [(private, fraction), (api, 1 - fraction)],
               ["Allow API routing only for approved data classes. Validate each route independently."]),
        option("sovereign", "Self-managed sovereign GPU cluster", [(private, 1)],
               ["Confirm hardware capacity, operating costs, and target-region placement."]),
    ]
    priced = [entry for entry in options if entry.get("annual_expected_usd") is not None]
    cheapest = min(priced, key=lambda entry: entry["annual_expected_usd"], default=None)
    if any(entry.get("blocker") for entry in options):
        verdict = "Resolve the context or capacity limits shown before comparing all three tracks."
    elif cheapest and len(priced) == 3:
        verdict = (f"{cheapest['title']} has the lowest modeled 12-month cost across all three options. "
                   "Confirm placement and workload quality before selecting it.")
    else:
        verdict = "A cost-based comparison requires planning rates for both the managed endpoint and private GPU infrastructure."
    return {"options": options, "verdict": verdict,
            "shared_components": [item.model_dump() for item in config.components],
            "engineering_cost": config.one_time_usd, "private_reference_hardware": fallback}


def qualify(config, result, benchmark: BenchmarkImport | None, price: PriceImport | None, owner: bool,
            now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    sizing = result["sizing"]
    peak = result["cases"][-1]
    target_input = max(case["input_tokens"] for case in result["cases"])
    target_output = max(case["output_tokens"] for case in result["cases"])
    target_context = max(case["context_tokens"] for case in result["cases"])
    target_calls = peak["burst_calls_per_second"]
    target_concurrency = max(case["burst_in_flight"] for case in result["cases"])
    compatible = bool(benchmark and not config.estate and config.availability_confirmed and config.data_policy_confirmed
                      and all(getattr(benchmark, key) == getattr(config, key) for key in DEPLOYMENT_FIELDS)
                      and benchmark.tested_replicas == sizing["planned_replicas"]
                      and benchmark.gpus_per_replica == sizing["gpus_per_replica"])

    def workload_passes(item, requested):
        return (
            item.observed_calls_per_second >= requested and item.sustained_calls_per_second >= requested
            and item.tested_input_tokens >= target_input and item.tested_output_tokens >= target_output
            and item.max_context_tokens >= target_context and item.max_in_flight >= target_concurrency
            and item.p95_ttft_ms <= config.ttft_slo_ms and item.p95_tpot_ms <= config.tpot_slo_ms
            and not item.oom_errors and item.error_rate <= 0.01
        )

    conditions = {}
    for metric in benchmark.measurements if benchmark else []:
        match_outage = (
            metric.failed_replicas >= config.replicas_per_failure_domain
            if metric.scenario == "failover" else metric.failed_replicas == 0
        )
        conditions[metric.scenario] = bool(compatible and match_outage and workload_passes(metric, target_calls))
    price_valid = bool(
        price and price.expires_at.tzinfo and price.expires_at > now
        and (price.provider, price.region, price.sku) == (config.provider, config.region, config.sku)
        and (all(api_token_cost(case, price) is not None for case in result["cases"])
             if config.mode == "managed_api" else price.gpu_usd_per_hour is not None)
    )
    gates = {
        "compatible_benchmark": bool(compatible and conditions.get("steady") and conditions.get("burst")
                                     and (config.mode != "managed_endpoint" or conditions.get("cold_start"))),
        "failure_capacity": bool(conditions.get("failover")
                                 and config.failover_replicas >= config.replicas_per_failure_domain
                                 and sizing["planned_replicas"] - config.replicas_per_failure_domain
                                 >= sizing["active_replicas"]),
        "current_price": price_valid,
        "operational_owner": owner,
    }
    scorecards = {}
    for item in benchmark.measurements if benchmark else []:
        goodput_comparable = (item.goodput_calls_per_second is not None and item.goodput_ttft_ms is not None
                              and item.goodput_ttft_ms <= config.ttft_slo_ms and item.goodput_tpot_ms is not None
                              and item.goodput_tpot_ms <= config.tpot_slo_ms)
        checks = {
            "ttft": item.p95_ttft_ms <= config.ttft_slo_ms,
            "tpot_or_itl": item.p95_tpot_ms <= config.tpot_slo_ms,
            "output_throughput": (item.output_tokens_per_second >= target_calls * peak["output_tokens"]
                                  if item.output_tokens_per_second is not None else None),
            "goodput": item.goodput_calls_per_second >= target_calls if goodput_comparable else None,
            "errors": not item.oom_errors and item.error_rate <= .01,
        }
        scorecards[item.scenario] = {"checks": checks, "grade": "C" if not conditions[item.scenario]
                                     or False in checks.values() else "B" if None in checks.values() else "A"}
    needed = {"steady", "burst", "failover"} | ({"cold_start"} if config.mode == "managed_endpoint" else set())
    grade = (max(card["grade"] for card in scorecards.values())
             if needed <= scorecards.keys() and scorecards else "C" if scorecards else None)
    return {"gates": gates, "scenarios": conditions, "ready": all(gates.values()),
            "benchmark_grade": grade, "benchmark_scorecards": scorecards}
