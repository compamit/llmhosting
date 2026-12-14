import csv
import io
import json
import re
from typing import Literal

from pydantic import Field

from app.assessment.models import BenchmarkImport, Contract, LoadMeasurement


class VendorRun(Contract):
    format: Literal["aiperf", "genai_perf", "vllm"]
    artifact: str = Field(min_length=1, max_length=512_000)
    measured_scope: dict = Field(default_factory=dict)


class VendorBenchmark(Contract):
    deployment: dict
    runs: list[VendorRun] = Field(min_length=1, max_length=4)


def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")


def _stats(report: dict, name: str, statistic: str):
    metric = report.get(name, {})
    if not isinstance(metric, dict):
        return None
    value = metric.get(statistic)
    if value in (None, "", "-", "N/A"):
        return None
    unit = metric.get("unit")
    if statistic == "p95" and unit not in (None, "ms", "milliseconds"):
        factor = {"ns": .000001, "us": .001, "s": 1000}.get(unit)
        if factor is None:
            raise ValueError(f"Unsupported latency unit {unit}")
        return float(value) * factor
    return float(value)


def normalize_benchmark(payload: VendorBenchmark) -> BenchmarkImport:
    measurements = []
    for run in payload.runs:
        raw = run.artifact.lstrip("\ufeff").strip()
        if run.format == "genai_perf" and not raw.startswith("{"):
            report = {}
            for line in csv.DictReader(io.StringIO(raw)):
                row = {_key(key): value for key, value in line.items() if key is not None}
                name = _key(row.get("metric") or "")
                if not name:
                    continue
                report[name] = row
        else:
            report = json.loads(raw)
        if not isinstance(report, dict):
            raise ValueError("Vendor benchmark reports must be JSON objects or a GenAI-Perf metrics CSV")

        if run.format == "vllm":
            metrics = {
                "p95_ttft_ms": report.get("p95_ttft_ms"), "p95_tpot_ms": report.get("p95_tpot_ms"),
                "observed_calls_per_second": report.get("request_throughput"),
                "output_tokens_per_second": report.get("output_throughput"),
                "goodput_calls_per_second": report.get("request_goodput"),
            }
            completed, failed = report.get("completed"), report.get("failed")
            if isinstance(completed, int) and isinstance(failed, int) and completed >= 0 and failed >= 0 and completed + failed:
                metrics["sample_requests"] = completed + failed
                metrics["error_rate"] = failed / (completed + failed)
        else:
            metrics = {
                "p95_ttft_ms": _stats(report, "time_to_first_token", "p95") or _stats(report, "time_to_first_token_ms", "p95"),
                "p95_tpot_ms": _stats(report, "inter_token_latency", "p95") or _stats(report, "inter_token_latency_ms", "p95"),
                "observed_calls_per_second": _stats(report, "request_throughput", "avg") or
                _stats(report, "request_throughput_requests_sec", "avg") or _stats(report, "request_throughput_req_s", "avg"),
                "output_tokens_per_second": _stats(report, "output_token_throughput", "avg") or
                _stats(report, "output_token_throughput_tokens_sec", "avg"),
                "goodput_calls_per_second": _stats(report, "goodput", "avg"),
            }
            if run.format == "aiperf":
                rate = _stats(report, "request_error_rate", "avg")
                if rate is not None:
                    metrics["error_rate"] = rate / 100
        data = {**run.measured_scope, **{name: value for name, value in metrics.items() if value is not None}}
        required_scope = {"oom_errors", "error_rate", "failed_replicas", "sample_requests"}
        if missing := sorted(required_scope - data.keys()):
            raise ValueError(f"Add measured benchmark scope fields: {', '.join(missing)}")
        measurements.append(LoadMeasurement.model_validate(data))
    return BenchmarkImport.model_validate({**payload.deployment, "measurements": measurements})
