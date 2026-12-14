from math import ceil
from typing import Callable

from app.assessment.models import CASE_ORDER, DemandCase, EstateInput
from app.assessment.platform_sizing import size_platform


def calculate_estate(config: EstateInput, demand: Callable[[DemandCase], dict], gib: int) -> dict:
    profiles = {}
    for workload in config.workloads:
        for case in workload.cases:
            # Use the estate-wide count once. Fixed volume uses the cited observation window.
            profiles[workload.name, case.name] = demand(case.model_copy(update={"active_users": config.active_users}))
        rates = [profiles[workload.name, case]["burst_calls_per_second"] for case in CASE_ORDER]
        if rates != sorted(rates):
            raise ValueError(f"{workload.name}: low, expected and peak demand must increase")

    def plan(users: int, case: str) -> list[dict]:
        result = []
        for pool in config.pools:
            weights = {}
            kv_gib = utilization = 0
            for workload in config.workloads:
                if workload.pool != pool.name:
                    continue
                weights[workload.model_id] = workload.weights_gib
                profile = profiles[workload.name, case]
                scale = users / config.active_users if workload.driver_type == "marginal_user" else 1
                utilization += scale * profile["burst_calls_per_second"] / workload.estimated_calls_per_node_second
                kv_gib += ceil(scale * profile["burst_mean_in_flight"]) * profile["context_tokens"] * workload.kv_bytes_per_token / gib
            resident_gib = sum(weights.values()) + pool.runtime_gib_per_node
            cache_budget = pool.gpu_memory_gib * pool.gpus_per_node * (1 - pool.memory_headroom) - resident_gib
            if weights and (cache_budget < 0 or (cache_budget == 0 and kv_gib > 0)):
                raise ValueError(f"{pool.name}: resident models leave insufficient VRAM per node")
            active = max(1, ceil(utilization / pool.utilization_target), ceil(kv_gib / cache_budget) if kv_gib else 0) if weights else 0
            nodes = active + pool.failover_nodes if active else 0
            cost = nodes * pool.monthly_usd_per_node if pool.monthly_usd_per_node is not None else (None if nodes else 0)
            result.append({"pool": pool.name, "role": pool.role, "active_nodes": active, "nodes": nodes,
                           "gpus": nodes * pool.gpus_per_node, "resident_gib_per_node": round(resident_gib, 3),
                           "pool_kv_gib": round(kv_gib, 3), "node_equivalent_utilization": round(utilization, 5),
                           "monthly_usd": cost})
        return result

    def platform_at(users):
        return size_platform(config.platform, {
            workload.name: profiles[workload.name, "peak"]["burst_calls_per_second"] *
            (users / config.active_users if workload.driver_type == "marginal_user" else 1)
            for workload in config.workloads
        })

    platform, platform_services = platform_at(config.active_users)

    def pool_cost(pools):
        return sum(row["monthly_usd"] for row in pools) if all(row["monthly_usd"] is not None for row in pools) else None

    cases = {case: plan(config.active_users, case) for case in CASE_ORDER}
    baseline = pool_cost(cases["peak"])
    previous = {row["pool"]: row["nodes"] for row in cases["peak"]}
    previous_services = {row["name"]: row["replicas"] for row in platform_services}
    steps = []
    for additional in range(1, config.additional_users + 1):
        users = config.active_users + additional
        rows = plan(users, "peak")
        nodes = {row["pool"]: row["nodes"] for row in rows}
        current_platform, services = platform_at(users)
        service_nodes = {row["name"]: row["replicas"] for row in services}
        if nodes != previous or service_nodes != previous_services:
            steps.append({"users": users, "nodes_added": {key: nodes[key] - previous[key] for key in nodes
                                                         if nodes[key] != previous[key]}, "monthly_usd": pool_cost(rows)})
            if service_nodes != previous_services:
                steps[-1]["service_replicas_added"] = {key: service_nodes[key] - previous_services[key] for key in service_nodes
                                                        if service_nodes[key] != previous_services[key]}
                steps[-1]["platform_monthly_usd"] = current_platform["monthly_usd"]
        previous = nodes
        previous_services = service_nodes
    horizon = pool_cost(rows)
    rules = {rule.jurisdiction: rule for rule in config.jurisdiction_rules}
    topologies = []
    for option in config.topologies:
        sites = []
        for site in option.sites:
            rule = rules.get(site.jurisdiction)
            sites.append({**site.model_dump(), "status": ("eligible" if rule.eligible else "blocked") if rule else "pending",
                          "policy_source": rule.source if rule else None})
        states = {site["status"] for site in sites}
        status = "blocked" if "blocked" in states else "pending" if "pending" in states else "eligible"
        annual = sum(site["monthly_usd"] for site in sites) * 12 if all(site["monthly_usd"] is not None for site in sites) else None
        topologies.append({"kind": option.kind, "sites": sites, "status": status, "annual_usd": annual})
    economics = None
    if costs := config.cloud_kit_costs:
        comparison = [{"month": month, "cloud_usd": round(costs.cloud_upfront_usd + month * costs.cloud_monthly_usd, 2),
                       "kit_usd": round(costs.kit_upfront_usd + month * costs.kit_monthly_usd, 2)} for month in range(37)]
        economics = {"series": comparison, "kit_payback_month": next(
            (row["month"] for row in comparison if row["kit_usd"] <= row["cloud_usd"]), None)}

    platform_delta = (current_platform["monthly_usd"] - platform["monthly_usd"]
                      if current_platform["monthly_usd"] is not None and platform["monthly_usd"] is not None else None)
    return {"cases": cases, "platform": platform, "platform_services": platform_services, "workloads": [
        {"name": workload.name, "driver_type": workload.driver_type, "pool": workload.pool,
         "citation": workload.citation, "profiles": [profiles[workload.name, case] for case in CASE_ORDER]}
        for workload in config.workloads], "capacity_steps": steps, "topologies": topologies, "cloud_vs_kit": economics,
        "peak_gpu_monthly_usd": baseline,
        "peak_combined_monthly_usd": round(baseline + platform["monthly_usd"], 2)
        if baseline is not None and platform["monthly_usd"] is not None else None,
        "marginal_gpu_usd_per_user": round((horizon - baseline) / config.additional_users, 2)
        if horizon is not None and baseline is not None else None,
        "marginal_combined_usd_per_user": round((horizon - baseline + platform_delta) / config.additional_users, 2)
        if horizon is not None and baseline is not None and platform_delta is not None else None,
        "basis": "planning_estimate"}
