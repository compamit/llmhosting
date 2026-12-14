import json

import pytest

from app.assessment.benchmarks import VendorBenchmark, normalize_benchmark
from app.assessment.engine import GIB, calculate, qualify
from app.assessment.models import AssessmentInput, DemandCase, EstateInput
from app.assessment.models import PlatformService
from app.assessment.platform_sizing import size_platform
from test_assessment import inputs, measured


def configure(base=None, **changes):
    return AssessmentInput.model_validate({**(base or inputs()).model_dump(), **changes})


def test_deepseek_mla_and_moe_physics():
    config = configure(inputs("self_hosted"), parameters_b=671, active_params_b=37, gpu_memory_gib=141,
                       weight_bits=8, attention_type="mla", attention_layers=61, d_kv_latent=512, d_rope=64,
                       gpu_bandwidth_gbps=2000, bandwidth_efficiency=.5, gpu_prefill_tflops=1000,
                       compute_efficiency=.5, runtime_gib=3)
    result = calculate(config)
    peak = result["cases"][-1]["infrastructure"]
    assert peak["kv_bytes_per_token"] == 70_272
    assert peak["weights_gib"] == pytest.approx(671e9 / GIB, abs=.001)
    assert peak["runtime_gib"] == 3
    assert result["sizing"]["gpus_per_replica"] == 8
    assert peak["decode_weight_bandwidth_tps"] == pytest.approx(8000 / 37, abs=.01)
    assert peak["prefill_compute_ms"] == pytest.approx(18.5)


def test_qwen_gib_and_gpt_oss_active_weights():
    base = inputs("self_hosted")
    qwen = configure(base, parameters_b=7.61, weight_overhead_factor=1.12, runtime_gib=2, attention_layers=28,
                     kv_heads=4, head_dimension=128)
    peak = calculate(qwen)["cases"][-1]["infrastructure"]
    assert peak["weights_gib"] == pytest.approx(14.17, abs=.01)
    assert peak["kv_bytes_per_token"] == 57_344
    assert peak["runtime_gib"] == 2
    gpt_oss = configure(base, parameters_b=117, active_params_b=5.1, weight_bits=4, gpu_memory_gib=96,
                        gpu_bandwidth_gbps=1000, bandwidth_efficiency=.5)
    peak = calculate(gpt_oss)["cases"][-1]["infrastructure"]
    assert peak["weights_gib"] == pytest.approx(58.5e9 / GIB, abs=.001)
    assert peak["decode_weight_bandwidth_tps"] == pytest.approx(500 / 2.55, abs=.01)


def test_prompt_cache_rates_leave_unpriced_meter_unavailable():
    base = inputs()
    cases = [case.model_copy(update={"prompt_cache_read_fraction": .25, "prompt_cache_write_fraction": .125})
             for case in base.cases]
    assert calculate(configure(base, cases=cases))["monthly_cost_range_usd"] is None
    result = calculate(configure(base, cases=cases, cache_read_usd_per_million=.2, cache_write_usd_per_million=3))
    expected = result["cases"][1]
    assert expected["cache_read_tokens"] == 250
    assert expected["cache_write_tokens"] == 125
    assert expected["monthly_usd"] == pytest.approx(4283.6)
    with pytest.raises(ValueError, match="at most one"):
        DemandCase.model_validate({**cases[0].model_dump(), "prompt_cache_read_fraction": .95})


def test_estate_fixed_workload_threshold_platform_and_regional_policy():
    base = inputs()
    task = {"model_id": "test", "pool": "Primary", "estimated_calls_per_node_second": 2,
            "weights_gib": 10, "kv_bytes_per_token": 0}
    fixed_cases = [case.model_copy(update={"observed_work_units": volume, "interval_seconds": 633600})
                   for case, volume in zip(base.cases, (30000, 32500, 35000), strict=True)]
    user_cases = [case.model_copy(update={"interval_seconds": 100, "turns_per_user": 1}) for case in base.cases]
    estate = EstateInput.model_validate({
        "active_users": 140, "additional_users": 20, "pools": [
            {"name": "Primary", "role": "reasoning", "gpus_per_node": 1, "gpu_memory_gib": 48,
             "monthly_usd_per_node": 500},
        ], "workloads": [
            {**task, "name": "Tickets", "cases": fixed_cases, "driver_type": "fixed_estate", "citation": "Volume sheet, D5"},
            {**task, "name": "Assistant", "cases": user_cases, "driver_type": "marginal_user"},
        ], "platform": [{"name": "Vector search", "replicas": 2, "vcpu_per_replica": 4, "ram_gib_per_replica": 12,
                         "block_tib_per_replica": .5, "object_tib": 1, "monthly_usd": 250}],
        "topologies": [{"kind": "sovereign", "sites": [{"region": "Restricted demo", "jurisdiction": "XX", "monthly_usd": 55}]},
                       {"kind": "central", "sites": [{"region": "Unreviewed demo", "jurisdiction": "YY", "monthly_usd": 25}]}],
        "jurisdiction_rules": [{"jurisdiction": "XX", "eligible": False, "source": "Demo procurement decision"}],
        "cloud_kit_costs": {"cloud_monthly_usd": 1000, "kit_upfront_usd": 3000, "kit_monthly_usd": 500},
    })
    result = calculate(configure(base, estate=estate))["estate"]
    assert result["workloads"][0]["profiles"][-1]["burst_calls_per_second"] == pytest.approx(35000 / 633600)
    assert result["workloads"][0]["citation"] == "Volume sheet, D5"
    assert result["cases"]["peak"][0]["resident_gib_per_node"] == 10
    assert result["cases"]["peak"][0]["nodes"] == 1
    assert result["capacity_steps"] == [{"users": 145, "nodes_added": {"Primary": 1}, "monthly_usd": 1000}]
    assert result["marginal_gpu_usd_per_user"] == 25
    assert result["platform"] == {"vcpu": 8, "ram_gib": 24, "block_tib": 1, "object_tib": 1, "monthly_usd": 250}
    assert result["peak_combined_monthly_usd"] == 750
    assert [option["status"] for option in result["topologies"]] == ["blocked", "pending"]
    assert result["cloud_vs_kit"]["kit_payback_month"] == 6


def test_platform_service_scales_with_named_peak_load_and_vector_storage():
    service = PlatformService(name="Search", replicas=1, vcpu_per_replica=4, ram_gib_per_replica=8,
                              workloads=["Retrieval"], cpu_seconds_per_call=.04, target_cpu_utilization=.5,
                              vector_count=2**20, vector_dimensions=1024, vector_element_bytes=4,
                              index_storage_factor=2, block_tib_per_replica=.125, object_tib=.5,
                              monthly_usd_per_replica=120)
    footprint, details = size_platform([service], {"Retrieval": 125, "Unrelated": 1000})
    assert details[0]["replicas"] == 3
    assert footprint == {"vcpu": 12, "ram_gib": 24, "block_tib": .3984, "object_tib": .5, "monthly_usd": 360}


@pytest.mark.parametrize(("vendor", "artifact"), [
    ("vllm", json.dumps({"request_throughput": 4, "output_throughput": 2500, "p95_ttft_ms": 350, "p95_tpot_ms": 30})),
    ("aiperf", json.dumps({"request_throughput": {"avg": 4}, "output_token_throughput": {"avg": 2500},
                           "time_to_first_token": {"unit": "ms", "p95": 350},
                           "inter_token_latency": {"unit": "ms", "p95": 30}})),
    ("genai_perf", "Metric,avg,p95\nTime To First Token (ms),250,350\nInter Token Latency (ms),24,30\n"
                   "Request Throughput (requests/sec),4,\nOutput Token Throughput (tokens/sec),2500,\n"),
])
def test_vendor_benchmark_reports_and_weakest_link_grade(vendor, artifact):
    config = inputs()
    result = calculate(config)
    scope = measured(config, result).model_dump()
    measurements = scope.pop("measurements")
    for item in measurements:
        item.update(goodput_calls_per_second=4, goodput_ttft_ms=400, goodput_tpot_ms=60)
    benchmark = normalize_benchmark(VendorBenchmark(deployment=scope, runs=[
        {"format": vendor, "artifact": artifact, "measured_scope": item} for item in measurements
    ]))
    assert benchmark.measurements[0].output_tokens_per_second == 2500
    assert qualify(config, result, benchmark, None, True)["benchmark_grade"] == "A"
    benchmark.measurements[-1].goodput_ttft_ms = None
    assert qualify(config, result, benchmark, None, True)["benchmark_grade"] == "B"
    benchmark.measurements[-1].observed_calls_per_second = 2
    assert qualify(config, result, benchmark, None, True)["benchmark_grade"] == "C"
