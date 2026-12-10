from datetime import datetime, timezone
from math import ceil

from app.assessment.models import AssessmentInput, BenchmarkImport, DemandCase, PriceImport


GIB = 1024**3
CASE_ORDER = ("low", "expected", "peak")
DEPLOYMENT_FIELDS = ("model_id", "runtime", "precision", "sku", "provider", "region")


def demand(case: DemandCase) -> dict:
    turns = case.active_users * case.turns_per_user / case.interval_seconds
    calls = turns * case.calls_per_turn * (1 - case.cache_hit_rate)
    burst_calls = calls * case.burst_multiplier
    input_tokens = sum((case.system_tokens, case.user_tokens, case.tool_tokens,
                        case.history_tokens, case.retrieval_tokens))
    return {
        "name": case.name, "turns_per_second": turns, "calls_per_second": calls,
        "burst_calls_per_second": burst_calls,
        "mean_in_flight": calls * case.service_seconds,
        "burst_in_flight": ceil(burst_calls * case.service_seconds),
        "input_tokens": input_tokens, "output_tokens": case.generation_tokens,
        "context_tokens": input_tokens + case.generation_tokens,
        "requests_per_minute": ceil(burst_calls * 60),
        "tokens_per_minute": ceil(burst_calls * (input_tokens + case.generation_tokens) * 60),
    }


def calculate(config: AssessmentInput, price: PriceImport | None = None) -> dict:
    profiles = sorted((demand(case) for case in config.cases), key=lambda d: CASE_ORDER.index(d["name"]))
    if [case["burst_calls_per_second"] for case in profiles] != sorted(case["burst_calls_per_second"] for case in profiles):
        raise ValueError("Low, expected, and peak traffic must be in ascending order")
    if max(case["context_tokens"] for case in profiles) > config.model_context:
        raise ValueError("Input context and generation reserve exceed the model context limit")

    unit_capacity = config.estimated_calls_per_replica_second
    for case in profiles:
        active = max(1, ceil(case["burst_calls_per_second"] / unit_capacity))
        planned = active + config.failover_replicas
        result = {"active_replicas": active, "planned_replicas": planned,
                  "estimated_capacity_calls_per_second": active * unit_capacity}
        if config.mode == "managed_api":
            result.update(gpus_per_replica=0, total_gpus=0)
        else:
            per_replica_context = ceil(case["burst_in_flight"] / active) * case["context_tokens"]
            kv_gib = per_replica_context * config.kv_bytes_per_token / GIB
            weights_gib = config.parameters_b * 1e9 * config.weight_bits / 8 / GIB
            needed = kv_gib + weights_gib + config.runtime_gib
            count = next((n for n in (1, 2, 4, 8)
                          if needed <= n * config.gpu_memory_gib * (1 - config.headroom_fraction)), None)
            if count is None:
                raise ValueError(f"{case['name']} case exceeds the capacity of eight GPUs per replica")
            result.update(
                gpus_per_replica=count, total_gpus=count * planned,
                weights_gib=round(weights_gib, 3), kv_cache_gib=round(kv_gib, 3),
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
            if rates.input_usd_per_million is not None and rates.output_usd_per_million is not None:
                compute = calls_monthly * (case["input_tokens"] * rates.input_usd_per_million +
                                          case["output_tokens"] * rates.output_usd_per_million) / 1e6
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
        "assumptions": [
            "Demand cases are scenario bounds. Peak concurrency is arrival rate × service time, rounded up.",
            "All cost cases use peak-provisioned capacity. Whole VM billing is rounded up per replica where applicable.",
            "Managed API capacity uses planning units. Provider quotas and billed token tiers need confirmation.",
        ],
    }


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
    compatible = bool(benchmark and config.availability_confirmed and config.data_policy_confirmed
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
        and ((price.input_usd_per_million is not None and price.output_usd_per_million is not None)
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
    return {"gates": gates, "scenarios": conditions, "ready": all(gates.values())}
