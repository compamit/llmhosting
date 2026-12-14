import type { WorkloadEvidenceLink } from './WorkloadEvidence';
import type { HostingPolicy } from './components/LineageDetails';
import type { EstateInput, EstateResult } from './components/EstateWorkspace';

export type Mode = 'managed_api' | 'managed_endpoint' | 'self_hosted';
export interface DemandCase {
  name: 'low' | 'expected' | 'peak';
  active_users: number; interval_seconds: number; turns_per_user: number; calls_per_turn: number;
  observed_work_units?: number | null; turns_per_work_unit?: number;
  observed_ttft_ms?: number | null; observed_tpot_ms?: number | null;
  cache_hit_rate: number; service_seconds: number; burst_multiplier: number;
  prompt_cache_read_fraction?: number; prompt_cache_write_fraction?: number;
  system_tokens: number; user_tokens: number; tool_tokens: number; history_tokens: number;
  retrieval_tokens: number; generation_tokens: number;
}

export interface Component {
  name: string; quantity: number; unit: string; monthly_usd: number;
}

export interface PlanInputs {
  task: string; cases: DemandCase[]; model_id: string; runtime: string; precision: string;
  model_context: number; mode: Mode; sku: string; region: string; provider: string;
  availability_confirmed: boolean; data_policy_confirmed: boolean;
  failover_replicas: number; replicas_per_failure_domain: number;
  estimated_calls_per_replica_second: number; parameters_b: number; weight_bits: number;
  gpu_memory_gib: number; kv_bytes_per_token: number; headroom_fraction: number; runtime_gib: number;
  attention_layers?: number | null; kv_heads?: number | null; head_dimension?: number | null;
  attention_type?: 'mha' | 'gqa' | 'mla'; d_kv_latent?: number | null; d_rope?: number | null;
  active_params_b?: number | null; gpu_bandwidth_gbps?: number | null; gpu_prefill_tflops?: number | null;
  bandwidth_efficiency?: number | null; compute_efficiency?: number | null;
  kv_element_bytes?: number; weight_overhead_factor?: number; sequence_slots_per_replica?: number | null;
  private_request_fraction?: number;
  cpu_seconds_per_call: number; ram_gib_per_replica: number; active_hours_per_month: number;
  gpu_billed_hours_per_month: number; task_success_rate: number; ttft_slo_ms: number;
  tpot_slo_ms: number; month_one_adoption: number; ramp_months: number; one_time_usd: number;
  components: Component[];
  estate?: EstateInput | null;
  input_usd_per_million: number | null; output_usd_per_million: number | null; gpu_usd_per_hour: number | null;
  cache_read_usd_per_million?: number | null; cache_write_usd_per_million?: number | null;
}

export interface CaseResult {
  name: string; burst_calls_per_second: number; mean_in_flight: number; burst_in_flight: number;
  input_tokens: number; output_tokens: number; context_tokens: number;
  requests_per_minute: number; tokens_per_minute: number;
  monthly_usd: number | null; cost_per_successful_task: number | null; cumulative_usd?: number[];
  infrastructure: { kv_cache_gib?: number; weights_gib?: number; planned_host_vcpu?: number; planned_host_ram_gib?: number;
    runtime_gib?: number; usable_vram_gib?: number; memory_sequence_slots?: number | null;
    decode_weight_bandwidth_tps?: number; prefill_compute_ms?: number; compute_bottleneck?: boolean };
}
export interface Result {
  cases: CaseResult[];
  sizing: { active_replicas: number; planned_replicas: number; gpus_per_replica: number; total_gpus: number };
  components: Component[];
  monthly_cost_range_usd: [number, number] | null; price_basis: string; assumptions: string[];
  estate?: EstateResult;
}
export interface Assessment {
  version_id: string; label: string;
  plan: { revision: number; inputs: PlanInputs; result: Result; stale?: boolean;
    workload_evidence?: Record<string, WorkloadEvidenceLink> } | null;
  approval: { id: string; decision: string; owner_team: string; checklist: Readiness } | null;
}
export interface Measurement {
  scenario: string; observed_calls_per_second: number; sustained_calls_per_second: number;
  p95_ttft_ms: number; p95_tpot_ms: number; max_in_flight: number; failed_replicas: number;
}
export interface Benchmark {
  id: string; model_id: string; runtime: string; precision: string; sku: string; provider: string;
  region: string; source: string; measurements: Measurement[];
}
export interface Price {
  id: string; provider: string; region: string; sku: string; expires_at: string; source: string;
}
export interface Readiness {
  ready: boolean; revision: number; gates: Record<string, boolean>; scenarios: Record<string, boolean>;
  measurements: Measurement[]; priced_result: Result | null;
  hosting_policy?: HostingPolicy;
  benchmark_grade?: 'A' | 'B' | 'C' | null;
  benchmark_scorecards?: Record<string, { grade: 'A' | 'B' | 'C'; checks: Record<string, boolean | null> }>;
}

export const gateNames: Record<string, string> = {
  compatible_benchmark: 'Compatible benchmark evidence',
  failure_capacity: 'Validated failure capacity',
  current_price: 'Current price snapshot',
  operational_owner: 'Named operational ownership',
};
export const labels: Record<Mode, string> = {
  managed_api: 'Managed model API',
  managed_endpoint: 'Managed or serverless GPU endpoint',
  self_hosted: 'Self-managed or edge Infrastructure',
};

export function startingInputs(task: string): PlanInputs {
  return {
    task: task.replace(/\s+/g, ' ').trim().slice(0, 150) || 'Enterprise assistant',
    cases: (['low', 'expected', 'peak'] as const).map((name, i) => ({
      name, active_users: [50, 100, 200][i], interval_seconds: 3600, turns_per_user: 2, calls_per_turn: 1,
      cache_hit_rate: 0, service_seconds: 8, burst_multiplier: [1, 1, 2][i], system_tokens: 400,
      user_tokens: 200, tool_tokens: 0, history_tokens: 800, retrieval_tokens: [0, 1200, 3000][i],
      generation_tokens: 800,
    })),
    model_id: 'Candidate model', runtime: 'Provider API', precision: 'Provider managed', model_context: 8192,
    mode: 'managed_api', sku: 'Unselected', region: 'Unselected', provider: 'Unselected',
    availability_confirmed: false, data_policy_confirmed: false, failover_replicas: 1,
    replicas_per_failure_domain: 1, estimated_calls_per_replica_second: 1,
    parameters_b: 8, weight_bits: 16, gpu_memory_gib: 24, kv_bytes_per_token: 131072,
    headroom_fraction: .15, runtime_gib: 2, cpu_seconds_per_call: .08, ram_gib_per_replica: 16,
    active_hours_per_month: 160, gpu_billed_hours_per_month: 730, task_success_rate: .95,
    ttft_slo_ms: 700, tpot_slo_ms: 80, month_one_adoption: .25, ramp_months: 6, one_time_usd: 0,
    components: [], input_usd_per_million: null, output_usd_per_million: null, gpu_usd_per_hour: null,
  };
}

export function currency(value: number | null | undefined, maximumFractionDigits = 2) {
  return typeof value === 'number' ? new Intl.NumberFormat('en-US', {
    style: 'currency', currency: 'USD', maximumFractionDigits,
  }).format(value) : 'Unavailable';
}

export const formatNumber = (value: number | undefined, digits = 2) =>
  value === undefined ? '—' : new Intl.NumberFormat('en-US', { maximumFractionDigits: digits }).format(value);
