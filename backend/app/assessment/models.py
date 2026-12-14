from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class DemandCase(Contract):
    name: Literal["low", "expected", "peak"]
    active_users: int = Field(ge=1, le=100_000_000)
    interval_seconds: int = Field(ge=1, le=31_536_000)
    turns_per_user: float = Field(gt=0, le=100_000)
    observed_work_units: float | None = Field(default=None, gt=0, le=10**12)
    turns_per_work_unit: float = Field(default=1, gt=0, le=100_000)
    calls_per_turn: float = Field(gt=0, le=1_000)
    cache_hit_rate: float = Field(default=0, ge=0, lt=1)
    service_seconds: float = Field(gt=0, le=86_400)
    observed_ttft_ms: float | None = Field(default=None, gt=0, le=3_600_000)
    observed_tpot_ms: float | None = Field(default=None, gt=0, le=3_600_000)
    burst_multiplier: float = Field(default=1, ge=1, le=1000)
    # Jointly observed/estimated scenario values, rather than independently added percentiles.
    system_tokens: int = Field(default=0, ge=0, le=10_000_000)
    user_tokens: int = Field(ge=1, le=10_000_000)
    tool_tokens: int = Field(default=0, ge=0, le=10_000_000)
    history_tokens: int = Field(default=0, ge=0, le=10_000_000)
    retrieval_tokens: int = Field(default=0, ge=0, le=10_000_000)
    generation_tokens: int = Field(ge=1, le=10_000_000)

    @model_validator(mode="after")
    def paired_latency(self):
        if (self.observed_ttft_ms is None) != (self.observed_tpot_ms is None):
            raise ValueError("Enter both observed latency values or leave both blank")
        return self


class Component(Contract):
    name: str = Field(min_length=1, max_length=100)
    monthly_usd: float = Field(ge=0, le=1_000_000_000)
    quantity: float = Field(default=1, gt=0, le=1_000_000)
    unit: str = Field(default="component", min_length=1, max_length=60)


class AssessmentInput(Contract):
    task: str = Field(min_length=1, max_length=150)
    cases: list[DemandCase] = Field(min_length=3, max_length=3)
    model_id: str = Field(min_length=1, max_length=150)
    runtime: str = Field(min_length=1, max_length=100)
    precision: str = Field(min_length=1, max_length=40)
    model_context: int = Field(ge=16, le=10_000_000)
    mode: Literal["managed_api", "managed_endpoint", "self_hosted"]
    sku: str = Field(min_length=1, max_length=100)
    region: str = Field(min_length=1, max_length=64)
    provider: str = Field(min_length=1, max_length=64)
    availability_confirmed: bool = False
    data_policy_confirmed: bool = False
    failover_replicas: int = Field(default=1, ge=0, le=100_000)
    replicas_per_failure_domain: int = Field(default=1, ge=1, le=100_000)
    estimated_calls_per_replica_second: float = Field(gt=0, le=100_000)
    parameters_b: float = Field(default=0, ge=0, le=100_000)
    weight_bits: float = Field(default=16, gt=0, le=32)
    gpu_memory_gib: float = Field(default=0, ge=0, le=4096)
    # Must incorporate architecture, cache precision and sharding behavior.
    kv_bytes_per_token: int = Field(default=0, ge=0, le=100_000_000)
    attention_layers: int | None = Field(default=None, ge=1, le=1000)
    kv_heads: int | None = Field(default=None, ge=1, le=4096)
    head_dimension: int | None = Field(default=None, ge=1, le=4096)
    kv_element_bytes: int = Field(default=2, ge=1, le=4)
    weight_overhead_factor: float = Field(default=1, ge=1, le=3)
    sequence_slots_per_replica: int | None = Field(default=None, ge=1, le=1_000_000)
    private_request_fraction: float = Field(default=0.8, gt=0, lt=1)
    headroom_fraction: float = Field(default=0.15, ge=0.05, le=0.6)
    runtime_gib: float = Field(default=0, ge=0, le=4096)
    cpu_seconds_per_call: float = Field(default=0, ge=0, le=1_000)
    ram_gib_per_replica: float = Field(default=0, ge=0, le=100_000)
    active_hours_per_month: float = Field(default=160, gt=0, le=744)
    gpu_billed_hours_per_month: float = Field(default=730, gt=0, le=744)
    task_success_rate: float = Field(default=0.95, gt=0, le=1)
    ttft_slo_ms: float = Field(gt=0, le=600_000)
    tpot_slo_ms: float = Field(gt=0, le=600_000)
    month_one_adoption: float = Field(default=1, gt=0, le=1)
    ramp_months: int = Field(default=1, ge=1, le=36)
    one_time_usd: float = Field(default=0, ge=0, le=1_000_000_000)
    components: list[Component] = Field(default_factory=list, max_length=100)
    # Planning rates are user estimates until linked to an immutable price snapshot.
    input_usd_per_million: float | None = Field(default=None, ge=0, le=1_000_000)
    output_usd_per_million: float | None = Field(default=None, ge=0, le=1_000_000)
    gpu_usd_per_hour: float | None = Field(default=None, ge=0, le=1_000_000)

    @model_validator(mode="after")
    def consistent_cases(self):
        if {case.name for case in self.cases} != {"low", "expected", "peak"}:
            raise ValueError("Provide one low, expected and peak case")
        architecture = (self.attention_layers, self.kv_heads, self.head_dimension)
        if any(architecture) and not all(architecture):
            raise ValueError("Provide all three cache architecture dimensions or leave all blank")
        if self.mode != "managed_api" and (min(self.parameters_b, self.gpu_memory_gib) <= 0
                                           or (not self.kv_bytes_per_token and not all(architecture))):
            raise ValueError("GPU deployment requires model weight, GPU memory and KV-cache inputs")
        return self


class SaveAssessment(Contract):
    expected_revision: int = Field(ge=0)
    inputs: AssessmentInput
    selected_proposals: list[str] = Field(default_factory=list, max_length=39)


class PriceImport(Contract):
    provider: str = Field(min_length=1, max_length=64)
    region: str = Field(min_length=1, max_length=64)
    sku: str = Field(min_length=1, max_length=100)
    currency: Literal["USD"] = "USD"
    source: str = Field(min_length=1, max_length=2048)
    expires_at: datetime
    input_usd_per_million: float | None = Field(default=None, ge=0, le=1_000_000)
    output_usd_per_million: float | None = Field(default=None, ge=0, le=1_000_000)
    gpu_usd_per_hour: float | None = Field(default=None, ge=0, le=1_000_000)
    gpus_per_billing_unit: int = Field(default=1, ge=1, le=16)
    one_year_reservation_usd_per_vm: float | None = Field(default=None, gt=0, le=10**9)


class LoadMeasurement(Contract):
    scenario: Literal["steady", "burst", "cold_start", "failover"]
    sustained_calls_per_second: float = Field(gt=0, le=10_000_000)
    observed_calls_per_second: float = Field(gt=0, le=10_000_000)
    p95_ttft_ms: float = Field(gt=0, le=3_600_000)
    p95_tpot_ms: float = Field(gt=0, le=3_600_000)
    max_in_flight: int = Field(ge=1, le=10_000_000)
    max_context_tokens: int = Field(ge=1, le=10_000_000)
    tested_input_tokens: int = Field(ge=1, le=10_000_000)
    tested_output_tokens: int = Field(ge=1, le=10_000_000)
    failed_replicas: int = Field(default=0, ge=0, le=100_000)
    oom_errors: int = Field(default=0, ge=0)
    error_rate: float = Field(default=0, ge=0, le=1)
    sample_requests: int = Field(ge=1, le=100_000_000)


class BenchmarkImport(Contract):
    model_id: str = Field(min_length=1, max_length=150)
    runtime: str = Field(min_length=1, max_length=100)
    precision: str = Field(min_length=1, max_length=40)
    sku: str = Field(min_length=1, max_length=100)
    provider: str = Field(min_length=1, max_length=64)
    region: str = Field(min_length=1, max_length=64)
    source: str = Field(min_length=1, max_length=2048)
    tested_replicas: int = Field(ge=1, le=100_000)
    gpus_per_replica: int = Field(ge=0, le=8)
    measurements: list[LoadMeasurement] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def distinct_scenarios(self):
        if len({item.scenario for item in self.measurements}) != len(self.measurements):
            raise ValueError("Each measurement must have a distinct scenario")
        if any(item.failed_replicas >= self.tested_replicas for item in self.measurements):
            raise ValueError("At least one tested replica must remain available")
        return self


class ApprovalInput(Contract):
    assessment_revision: int = Field(ge=1)
    benchmark_id: UUID
    price_snapshot_id: UUID
    operational_owner_user_id: UUID
    operational_owner_team: str = Field(min_length=1, max_length=120)
    notes: str | None = Field(default=None, max_length=2000)
