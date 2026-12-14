def build_lineage(plan, result, price=None, policy=None):
    """Describe the saved calculation without recomputing or attributing uncited estimates to evidence."""
    config = plan["inputs"]
    evidence = plan.get("workload_evidence", {})
    pricing = price or config
    api = config["mode"] == "managed_api"
    reserved = bool(price and price.get("one_year_reservation_usd_per_vm") is not None)

    def inputs(values, keys):
        return {key: values[key] for key in keys if key in values and values[key] is not None}

    cases = []
    for case in result["cases"]:
        name = case["name"]
        values = next(row for row in config["cases"] if row["name"] == name)
        volume_keys = ("observed_work_units", "turns_per_work_unit") if values.get("observed_work_units") is not None else (
            "active_users", "turns_per_user")
        duration = ("observed_ttft_ms", "observed_tpot_ms") if values.get("observed_ttft_ms") is not None else ("service_seconds",)
        display = inputs(values, (*volume_keys, "interval_seconds", "calls_per_turn", "cache_hit_rate", "burst_multiplier",
                                   *duration, "system_tokens", "user_tokens", "tool_tokens", "history_tokens",
                                   "retrieval_tokens", "generation_tokens", "prompt_cache_read_fraction",
                                   "prompt_cache_write_fraction"))
        cases.append({"name": name, "inputs": display, "evidence": [
            {"field": key, **evidence[f"{name}.{key}"]} for key in display if f"{name}.{key}" in evidence
        ], "outputs": inputs(case, ("calls_per_second", "burst_calls_per_second", "burst_in_flight", "context_tokens",
                                    "input_tokens", "output_tokens", "uncached_input_tokens",
                                    "cache_read_tokens", "cache_write_tokens", "monthly_usd"))})
    keys = (("input_usd_per_million", "output_usd_per_million",
             "cache_read_usd_per_million", "cache_write_usd_per_million") if api else
            ("one_year_reservation_usd_per_vm", "gpus_per_billing_unit") if reserved else ("gpu_usd_per_hour",))
    cost_formula = ("Monthly calls × uncached input, cache read/write and output token charges + monthly supporting costs" if api else
                    "Billed VMs × yearly reservation price ÷ 12 + monthly supporting costs" if reserved else
                    "Billed GPUs × monthly billed hours × GPU-hour rate + monthly supporting costs")
    return {
        "revision": plan["revision"], "stale": plan.get("stale", False), "cases": cases,
        "policy": policy,
        **({"estate": {"inputs": config.get("estate"), "outputs": result["estate"]}} if "estate" in result else {}),
        "links": [
            *([{"source": "step2", "target": "step3", "label": "Applied evidence"}]
              if any(case["evidence"] for case in cases) else []),
            {"source": "step3", "target": "step6", "label": "Demand and concurrency"},
            {"source": "step5", "target": "step6", "label": "Serving configuration"},
            {"source": "step3" if api else "step6", "target": "step8",
             "label": "Token usage" if api else "Provisioned capacity"},
        ],
        "sizing": {"depends_on": ["Demand and concurrency", "Serving configuration"],
                   "inputs": inputs(config, ("model_id", "runtime", "precision", "region", "sku",
                                             "estimated_calls_per_replica_second", "sequence_slots_per_replica",
                                             "failover_replicas", "parameters_b", "active_params_b", "weight_bits",
                                             "attention_type", "d_kv_latent", "d_rope", "attention_layers", "kv_heads", "head_dimension",
                                             "gpu_bandwidth_gbps", "bandwidth_efficiency", "gpu_prefill_tflops", "compute_efficiency",
                                             "kv_element_bytes", "kv_bytes_per_token", "gpu_memory_gib",
                                             "runtime_gib", "headroom_fraction")),
                   "outputs": result["sizing"],
                   "peak_replica": result["cases"][-1]["infrastructure"]},
        "cost": {"depends_on": ["Demand and token mix"] if api else ["Peak-provisioned sizing"],
                 "formula": cost_formula, "inputs": {**inputs(config, ("active_hours_per_month",) if api else
                                                             () if reserved else ("gpu_billed_hours_per_month",)),
                                                     **inputs(pricing, keys)},
                 "components": result["components"], "price": price,
                 "price_basis": "Price snapshot" if price else "Scenario planning rates"},
    }
