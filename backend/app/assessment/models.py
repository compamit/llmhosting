from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


CASE_ORDER = ("low", "expected", "peak")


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
    prompt_cache_read_fraction: float = Field(default=0, ge=0, le=1)
    prompt_cache_write_fraction: float = Field(default=0, ge=0, le=1)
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
        if self.prompt_cache_read_fraction + self.prompt_cache_write_fraction > 1:
            raise ValueError("Prompt cache read and write shares must total at most one")
        if (self.observed_ttft_ms is None) != (self.observed_tpot_ms is None):
            raise ValueError("Enter both observed latency values or leave both blank")
        return self


class Component(Contract):
    name: str = Field(min_length=1, max_length=100)
    monthly_usd: float = Field(ge=0, le=1_000_000_000)
    quantity: float = Field(default=1, gt=0, le=1_000_000)
    unit: str = Field(default="component", min_length=1, max_length=60)


class PoolSpec(Contract):
    name: str = Field(min_length=1, max_length=80)
    role: Literal["reasoning", "agent_guard_embed", "reranker_ocr"]
    gpus_per_node: int = Field(ge=1, le=16)
    gpu_memory_gib: float = Field(gt=0, le=4096)
    utilization_target: float = Field(default=.75, ge=.01, le=1)
    memory_headroom: float = Field(default=.15, ge=0, lt=1)
    runtime_gib_per_node: float = Field(default=0, ge=0, le=65536)
    failover_nodes: int = Field(default=0, ge=0, le=100)
    monthly_usd_per_node: float | None = Field(default=None, ge=0, le=10**9)


class WorkloadSpec(Contract):
    name: str = Field(min_length=1, max_length=100)
    model_id: str = Field(min_length=1, max_length=150)
    pool: str = Field(min_length=1, max_length=80)
    driver_type: Literal["fixed_estate", "marginal_user"]
    cases: list[DemandCase] = Field(min_length=3, max_length=3)
    estimated_calls_per_node_second: float = Field(ge=.001, le=100_000)
    weights_gib: float = Field(ge=0, le=65536)
    kv_bytes_per_token: int = Field(ge=0, le=100_000_000)
    citation: str | None = Field(default=None, min_length=1, max_length=2048)
    observed_bundle_id: str | None = Field(default=None, min_length=1, max_length=150)

    @model_validator(mode="after")
    def check_cases(self):
        if {case.name for case in self.cases} != {"low", "expected", "peak"}:
            raise ValueError("Each estate workload requires one low, expected and peak case")
        if any((case.observed_work_units is not None) != (self.driver_type == "fixed_estate") for case in self.cases):
            raise ValueError("Fixed workloads need observed units. User-driven workloads use turns per user.")
        if self.observed_bundle_id and self.driver_type != "fixed_estate":
            raise ValueError("A business volume bundle applies to the fixed estate driver")
        return self


class PlatformService(Contract):
    name: str = Field(min_length=1, max_length=100)
    replicas: int = Field(default=1, ge=1, le=10000)
    vcpu_per_replica: float = Field(default=0, ge=0, le=100_000)
    ram_gib_per_replica: float = Field(default=0, ge=0, le=10**6)
    block_tib_per_replica: float = Field(default=0, ge=0, le=10**6)
    object_tib: float = Field(default=0, ge=0, le=10**9)
    monthly_usd: float | None = Field(default=None, ge=0, le=10**9)
    monthly_usd_per_replica: float | None = Field(default=None, ge=0, le=10**9)
    workloads: list[str] = Field(default_factory=list, max_length=30)
    cpu_seconds_per_call: float = Field(default=0, ge=0, le=1000)
    target_cpu_utilization: float = Field(default=.7, ge=.01, le=1)
    vector_count: int = Field(default=0, ge=0, le=10**12)
    vector_dimensions: int = Field(default=0, ge=0, le=16384)
    vector_element_bytes: int = Field(default=4, ge=1, le=8)
    index_storage_factor: float = Field(default=1, ge=1, le=100)

    @model_validator(mode="after")
    def valid_drivers(self):
        if self.cpu_seconds_per_call and (not self.workloads or self.vcpu_per_replica < .001):
            raise ValueError("CPU-driven platform sizing needs workload names and vCPUs per replica")
        if bool(self.vector_count) != bool(self.vector_dimensions):
            raise ValueError("Provide both vector count and dimensions for vector index sizing")
        return self


class TopologySite(Contract):
    region: str = Field(min_length=1, max_length=64)
    jurisdiction: str = Field(pattern=r"^[A-Z]{2,3}$")
    monthly_usd: float | None = Field(default=None, ge=0, le=10**9)


class TopologyOption(Contract):
    kind: Literal["central", "two_hub", "sovereign"]
    sites: list[TopologySite] = Field(min_length=1, max_length=25)

    @model_validator(mode="after")
    def distinct_sites(self):
        if ((self.kind == "central" and len(self.sites) != 1)
                or (self.kind == "two_hub" and len(self.sites) != 2)
                or len({site.region.casefold() for site in self.sites}) != len(self.sites)):
            raise ValueError("Provide the required number of distinct sites for the topology")
        return self


class JurisdictionRule(Contract):
    jurisdiction: str = Field(pattern=r"^[A-Z]{2,3}$")
    eligible: bool
    source: str = Field(min_length=1, max_length=2048)


class CloudKitCosts(Contract):
    cloud_upfront_usd: float = Field(default=0, ge=0, le=10**12)
    cloud_monthly_usd: float = Field(ge=0, le=10**12)
    kit_upfront_usd: float = Field(ge=0, le=10**12)
    kit_monthly_usd: float = Field(ge=0, le=10**12)


class EstateInput(Contract):
    active_users: int = Field(ge=1, le=100_000_000)
    additional_users: int = Field(default=100, ge=1, le=500)
    pools: list[PoolSpec] = Field(min_length=1, max_length=20)
    workloads: list[WorkloadSpec] = Field(min_length=1, max_length=30)
    platform: list[PlatformService] = Field(default_factory=list, max_length=30)
    topologies: list[TopologyOption] = Field(default_factory=list, max_length=3)
    jurisdiction_rules: list[JurisdictionRule] = Field(default_factory=list, max_length=100)
    cloud_kit_costs: CloudKitCosts | None = None

    @model_validator(mode="after")
    def valid_mappings(self):
        pools = {pool.name for pool in self.pools}
        if len(pools) != len(self.pools) or any(workload.pool not in pools for workload in self.workloads):
            raise ValueError("Pool names must be unique and each workload must reference an existing pool")
        if len({workload.name for workload in self.workloads}) != len(self.workloads):
            raise ValueError("Workload names must be unique")
        names = {workload.name for workload in self.workloads}
        if any(set(service.workloads) - names for service in self.platform):
            raise ValueError("Platform services must reference workloads present in the estate")
        if len({service.name for service in self.platform}) != len(self.platform):
            raise ValueError("Platform service names must be unique")
        bundles = [workload.observed_bundle_id for workload in self.workloads if workload.observed_bundle_id]
        if len(bundles) != len(set(bundles)):
            raise ValueError("Use a cited work volume only once per estate to avoid counting it twice")
        if len({rule.jurisdiction for rule in self.jurisdiction_rules}) != len(self.jurisdiction_rules):
            raise ValueError("Use a single reviewed policy per jurisdiction")
        if len({option.kind for option in self.topologies}) != len(self.topologies):
            raise ValueError("Use a single option per topology")
        model_weights = {}
        for workload in self.workloads:
            key = (workload.pool, workload.model_id)
            if model_weights.setdefault(key, workload.weights_gib) != workload.weights_gib:
                raise ValueError("Use one resident weight footprint per model per pool")
        return self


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
    active_params_b: float | None = Field(default=None, gt=0, le=100_000)
    weight_bits: float = Field(default=16, gt=0, le=32)
    gpu_memory_gib: float = Field(default=0, ge=0, le=4096)
    # Must incorporate architecture, cache precision and sharding behavior.
    kv_bytes_per_token: int = Field(default=0, ge=0, le=100_000_000)
    attention_layers: int | None = Field(default=None, ge=1, le=1000)
    attention_type: Literal["mha", "gqa", "mla"] = "gqa"
    d_kv_latent: int | None = Field(default=None, ge=1, le=16384)
    d_rope: int | None = Field(default=None, ge=1, le=16384)
    kv_heads: int | None = Field(default=None, ge=1, le=4096)
    head_dimension: int | None = Field(default=None, ge=1, le=4096)
    kv_element_bytes: int = Field(default=2, ge=1, le=4)
    weight_overhead_factor: float = Field(default=1, ge=1, le=3)  # Legacy input. Use runtime_gib for overhead.
    gpu_bandwidth_gbps: float | None = Field(default=None, gt=0, le=100_000)
    gpu_prefill_tflops: float | None = Field(default=None, gt=0, le=100_000)
    bandwidth_efficiency: float | None = Field(default=None, gt=0, le=1)
    compute_efficiency: float | None = Field(default=None, gt=0, le=1)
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
    estate: EstateInput | None = None
    # Planning rates are user estimates until linked to an immutable price snapshot.
    input_usd_per_million: float | None = Field(default=None, ge=0, le=1_000_000)
    output_usd_per_million: float | None = Field(default=None, ge=0, le=1_000_000)
    cache_read_usd_per_million: float | None = Field(default=None, ge=0, le=1_000_000)
    cache_write_usd_per_million: float | None = Field(default=None, ge=0, le=1_000_000)
    gpu_usd_per_hour: float | None = Field(default=None, ge=0, le=1_000_000)

    @model_validator(mode="after")
    def consistent_cases(self):
        if {case.name for case in self.cases} != {"low", "expected", "peak"}:
            raise ValueError("Provide one low, expected and peak case")
        architecture = ((self.attention_layers, self.d_kv_latent, self.d_rope)
                        if self.attention_type == "mla"
                        else (self.attention_layers, self.kv_heads, self.head_dimension))
        if any(architecture) and not all(architecture):
            raise ValueError("Provide all three cache architecture dimensions or leave all blank")
        if self.active_params_b is not None and self.active_params_b > self.parameters_b:
            raise ValueError("Active parameters cannot exceed total parameters")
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
    cache_read_usd_per_million: float | None = Field(default=None, ge=0, le=1_000_000)
    cache_write_usd_per_million: float | None = Field(default=None, ge=0, le=1_000_000)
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
    output_tokens_per_second: float | None = Field(default=None, ge=0)
    goodput_calls_per_second: float | None = Field(default=None, ge=0)
    goodput_ttft_ms: float | None = Field(default=None, gt=0)
    goodput_tpot_ms: float | None = Field(default=None, gt=0)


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
