import { useState } from 'react';
import { Alert, Button, TextField } from '@mui/material';
import { Building2, Cpu, Plus, Users } from 'lucide-react';
import { currency, formatNumber, type DemandCase, type PlanInputs } from '../assessmentModel';

interface Pool {
  name: string; role: 'reasoning' | 'agent_guard_embed' | 'reranker_ocr'; gpus_per_node: number;
  gpu_memory_gib: number; utilization_target: number; memory_headroom: number; runtime_gib_per_node: number;
  failover_nodes: number; monthly_usd_per_node: number | null;
}
interface Workload {
  name: string; model_id: string; pool: string; driver_type: 'fixed_estate' | 'marginal_user';
  cases: DemandCase[]; estimated_calls_per_node_second: number;
  weights_gib: number; kv_bytes_per_token: number; citation: string | null;
  observed_bundle_id?: string | null;
}
export interface EstateInput {
  active_users: number; additional_users: number; pools: Pool[]; workloads: Workload[];
  platform: { name: string; replicas: number; vcpu_per_replica: number; ram_gib_per_replica: number;
    block_tib_per_replica: number; object_tib: number; monthly_usd: number | null;
    workloads?: string[]; cpu_seconds_per_call?: number; target_cpu_utilization?: number;
    vector_count?: number; vector_dimensions?: number; vector_element_bytes?: number; index_storage_factor?: number;
    monthly_usd_per_replica?: number | null }[];
  topologies: { kind: string; sites: { region: string; jurisdiction: string; monthly_usd: number | null }[] }[];
  jurisdiction_rules: { jurisdiction: string; eligible: boolean; source: string }[];
  cloud_kit_costs: { cloud_upfront_usd: number; cloud_monthly_usd: number; kit_upfront_usd: number; kit_monthly_usd: number } | null;
}
interface PoolResult {
  pool: string; gpus: number; nodes: number; active_nodes: number; resident_gib_per_node: number;
  pool_kv_gib: number; monthly_usd: number | null;
}
export interface EstateResult {
  cases: Record<'low' | 'expected' | 'peak', PoolResult[]>;
  platform: { vcpu: number; ram_gib: number; block_tib: number; object_tib: number; monthly_usd: number | null };
  platform_services?: { name: string; replicas: number; vcpu: number; ram_gib: number; block_tib: number; monthly_usd: number | null }[];
  workloads: { name: string; pool: string; citation: string | null; driver_type: Workload['driver_type'];
    evidence?: Record<string, { status: string; sources: { file_name: string; locator: Record<string, unknown>; excerpt?: string }[] }>;
    profiles: { name: string; burst_calls_per_second: number; burst_in_flight: number }[] }[];
  capacity_steps: { users: number; nodes_added: Record<string, number>; monthly_usd: number | null;
    service_replicas_added?: Record<string, number>; platform_monthly_usd?: number | null }[];
  topologies: { kind: string; status: string; annual_usd: number | null; sites: { region: string; status: string; policy_source: string | null }[] }[];
  cloud_vs_kit: { kit_payback_month: number | null; series: { month: number; cloud_usd: number; kit_usd: number }[] } | null;
  peak_gpu_monthly_usd: number | null; peak_combined_monthly_usd: number | null; marginal_gpu_usd_per_user: number | null;
  marginal_combined_usd_per_user?: number | null;
}
type SupportingInputs = Pick<EstateInput, 'platform' | 'topologies' | 'jurisdiction_rules' | 'cloud_kit_costs'>;

const num = (label: string, value: number | null, change: (value: number | null) => void, step = 'any') =>
  <TextField size="small" label={label} type="number" value={value ?? ''} slotProps={{ htmlInput: { min: 0, step } }}
    onChange={(event) => change(event.target.value === '' ? null : Number(event.target.value))} />;
const field = (label: string, value: string, change: (value: string) => void) =>
  <TextField size="small" label={label} value={value} onChange={(event) => change(event.target.value)} />;

export function estateWorkloadFromPlan(inputs: PlanInputs, name: string, pool: string): Workload {
  return {
    name, pool, model_id: inputs.model_id, driver_type: 'marginal_user',
    estimated_calls_per_node_second: inputs.estimated_calls_per_replica_second,
    weights_gib: inputs.parameters_b * 1e9 * inputs.weight_bits / 8 / 1024 ** 3,
    kv_bytes_per_token: inputs.kv_bytes_per_token, citation: null,
    cases: inputs.cases.map((item) => ({ ...item, observed_work_units: null })),
  };
}

function SupportingEditor({ value, update }: { value: EstateInput; update: (value: SupportingInputs) => void }) {
  const base = { platform: value.platform, topologies: value.topologies,
    jurisdiction_rules: value.jurisdiction_rules, cloud_kit_costs: value.cloud_kit_costs };
  const [source, setSource] = useState(() => JSON.stringify(base, null, 2));
  const [status, setStatus] = useState('');
  function apply() {
    try {
      const parsed = JSON.parse(source) as SupportingInputs;
      if (!Array.isArray(parsed.platform) || !Array.isArray(parsed.topologies) ||
          !Array.isArray(parsed.jurisdiction_rules) || !Object.hasOwn(parsed, 'cloud_kit_costs'))
        throw new Error('Use the four fields shown in the template');
      update({ platform: parsed.platform, topologies: parsed.topologies,
        jurisdiction_rules: parsed.jurisdiction_rules, cloud_kit_costs: parsed.cloud_kit_costs });
      setStatus('Applied to draft. Save the assessment to calculate.');
    } catch { setStatus('Enter valid JSON with platform, topologies, jurisdiction_rules, and cloud_kit_costs.'); }
  }
  return <details><summary>Platform, regional placement and cloud versus kit inputs</summary>
    <p>Enter measured platform resources, full site estimates and reviewed jurisdiction rules. Empty sections stay unpriced.</p>
    <TextField fullWidth multiline minRows={5} label="Supporting estimates JSON" value={source} onChange={(event) => {
      setSource(event.target.value); setStatus('');
    }} />
    <div className="topology-actions">
      <Button onClick={apply}>Apply supporting estimates</Button>
      <Button onClick={() => {
        setSource(JSON.stringify({
          platform: [{ name: 'Retrieval and ingestion', replicas: 1, vcpu_per_replica: 0, ram_gib_per_replica: 0,
            block_tib_per_replica: 0, object_tib: 0, monthly_usd: null, monthly_usd_per_replica: null,
            workloads: [], cpu_seconds_per_call: 0, target_cpu_utilization: .7, vector_count: 0,
            vector_dimensions: 0, vector_element_bytes: 4, index_storage_factor: 1 }],
          topologies: [{ kind: 'central', sites: [{ region: 'Replace with processing region', jurisdiction: 'XX', monthly_usd: null }] }],
          jurisdiction_rules: [],
          cloud_kit_costs: null,
        }, null, 2)); setStatus('Replace the template values with reviewed inputs.');
      }}>Show input template</Button>
    </div>
    {status && <p role="status">{status}</p>}
  </details>;
}

export function EstateEditor({ inputs, onChange }: { inputs: PlanInputs; onChange: (value: EstateInput | null) => void }) {
  const [caseName, setCaseName] = useState<DemandCase['name']>('expected');
  const estate = inputs.estate;
  const newPool = (name: string): Pool => ({ name, role: 'reasoning', gpus_per_node: 1,
    gpu_memory_gib: inputs.gpu_memory_gib, utilization_target: .75, memory_headroom: inputs.headroom_fraction,
    runtime_gib_per_node: inputs.runtime_gib, failover_nodes: 0, monthly_usd_per_node: null });
  const newWorkload = (name: string, pool: string) => estateWorkloadFromPlan(inputs, name, pool);
  const start = () => onChange({ active_users: inputs.cases.find((item) => item.name === 'expected')?.active_users ?? 1,
    additional_users: 100, pools: [newPool('Pool 1')], workloads: [newWorkload(inputs.task, 'Pool 1')],
    platform: [], topologies: [], jurisdiction_rules: [], cloud_kit_costs: null });
  const nextName = (names: string[], prefix: string) => {
    let index = names.length + 1;
    while (names.includes(`${prefix} ${index}`)) index++;
    return `${prefix} ${index}`;
  };
  if (!estate) return <section className="glass-panel panel-body assessment-panel">
    <h2><Building2 size={21} aria-hidden /> Multi-workload estate</h2>
    <Button startIcon={<Plus size={16} />} onClick={start}>Enable estate planning</Button>
  </section>;
  const editPool = (name: string, changes: Partial<Pool>) => onChange({ ...estate,
    pools: estate.pools.map((pool) => pool.name === name ? { ...pool, ...changes } : pool) });
  const editWorkload = (index: number, changes: Partial<Workload>) => onChange({ ...estate,
    workloads: estate.workloads.map((workload, i) => i === index ? { ...workload, ...changes } : workload) });

  return <section className="glass-panel panel-body assessment-panel estate-editor">
    <h2><Building2 size={21} aria-hidden /> Multi-workload estate</h2>
    <Alert severity="info">Planning estimate. Confirm pool capacity with a benchmark covering the combined load before production approval.</Alert>
    <div className="assessment-form">
      {num('Estate active users', estate.active_users, (value) => onChange({ ...estate, active_users: value ?? 0 }), '1')}
      {num('Additional users to simulate (up to 500)', estate.additional_users, (value) => onChange({ ...estate, additional_users: value ?? 0 }), '1')}
      <label className="assessment-select"><span>Workload demand case</span>
        <select value={caseName} onChange={(e) => setCaseName(e.target.value as DemandCase['name'])}>
          <option value="low">Low</option><option value="expected">Expected</option><option value="peak">Peak</option>
        </select>
      </label>
    </div>
    {estate.pools.map((pool) => <details key={pool.name}><summary><Cpu size={16} aria-hidden /> {pool.name} placement and price</summary>
      <div className="assessment-form">
        <label className="assessment-select"><span>Pool role</span><select value={pool.role}
          onChange={(e) => editPool(pool.name, { role: e.target.value as Pool['role'] })}>
          <option value="reasoning">Reasoning and generation</option><option value="agent_guard_embed">Agents, guardrails and embedding</option>
          <option value="reranker_ocr">Reranking and OCR</option>
        </select></label>
        {num('GPUs per node', pool.gpus_per_node, (value) => editPool(pool.name, { gpus_per_node: value ?? 0 }), '1')}
        {num('Memory per GPU (GiB)', pool.gpu_memory_gib, (value) => editPool(pool.name, { gpu_memory_gib: value ?? 0 }))}
        {num('Runtime per node (GiB)', pool.runtime_gib_per_node, (value) => editPool(pool.name, { runtime_gib_per_node: value ?? 0 }))}
        {num('Target utilization fraction', pool.utilization_target, (value) => editPool(pool.name, { utilization_target: value ?? 0 }))}
        {num('Memory headroom fraction', pool.memory_headroom, (value) => editPool(pool.name, { memory_headroom: value ?? 0 }))}
        {num('Failover nodes', pool.failover_nodes, (value) => editPool(pool.name, { failover_nodes: value ?? 0 }), '1')}
        {num('Monthly USD per node', pool.monthly_usd_per_node, (value) => editPool(pool.name, { monthly_usd_per_node: value }))}
      </div>
      <Button disabled={estate.pools.length === 1 || estate.workloads.some((workload) => workload.pool === pool.name)}
        onClick={() => onChange({ ...estate, pools: estate.pools.filter((item) => item.name !== pool.name) })}>Remove pool</Button>
    </details>)}
    {estate.workloads.map((workload, index) => {
      const item = workload.cases.find((entry) => entry.name === caseName)!;
      const editCase = (update: Partial<DemandCase>) =>
        editWorkload(index, { cases: workload.cases.map((entry) => entry.name === caseName ? { ...entry, ...update } : entry) });
      return <details key={index}><summary><Users size={16} aria-hidden /> {workload.name || 'Unnamed workload'}</summary>
        <div className="assessment-form">
          {field('Workload name', workload.name, (name) => editWorkload(index, { name }))}
          {field('Serving model', workload.model_id, (model_id) => editWorkload(index, { model_id }))}
          <label className="assessment-select"><span>Pool</span><select value={workload.pool}
            onChange={(event) => editWorkload(index, { pool: event.target.value })}>
            {estate.pools.map((pool) => <option key={pool.name}>{pool.name}</option>)}
          </select></label>
          <label className="assessment-select"><span>Volume driver</span><select value={workload.driver_type}
            onChange={(event) => {
              const driver = event.target.value as Workload['driver_type'];
              editWorkload(index, { driver_type: driver, observed_bundle_id: null,
                cases: workload.cases.map((entry) => ({ ...entry, observed_work_units: null })) });
            }}>
            <option value="marginal_user">Per active user</option><option value="fixed_estate">Fixed organizational volume</option>
          </select></label>
          {field('Demand source or citation', workload.citation ?? '', (citation) => editWorkload(index, { citation: citation || null }))}
          {workload.observed_bundle_id && <Button onClick={() =>
            editWorkload(index, { observed_bundle_id: null })}>Detach saved evidence link</Button>}
          {num('Calls/s per node for this workload', workload.estimated_calls_per_node_second, (value) =>
            editWorkload(index, { estimated_calls_per_node_second: value ?? 0 }))}
          {num('Resident model weights (GiB)', workload.weights_gib, (value) => editWorkload(index, { weights_gib: value ?? 0 }))}
          {num('KV cache bytes per token', workload.kv_bytes_per_token, (value) => editWorkload(index, { kv_bytes_per_token: value ?? 0 }), '1')}
          {num('Window in seconds', item.interval_seconds, (value) => editCase({ interval_seconds: value ?? 0 }), '1')}
          {workload.driver_type === 'fixed_estate' ? <>
            {num('Work units per window', item.observed_work_units ?? null, (value) => editCase({ observed_work_units: value }))}
            {num('Turns per work unit', item.turns_per_work_unit ?? 1, (value) => editCase({ turns_per_work_unit: value ?? 0 }))}
          </> : num('Turns per active user', item.turns_per_user, (value) => editCase({ turns_per_user: value ?? 0 }))}
          {num('Calls per turn', item.calls_per_turn, (value) => editCase({ calls_per_turn: value ?? 0 }))}
          {num('Burst multiplier', item.burst_multiplier, (value) => editCase({ burst_multiplier: value ?? 0 }))}
          {num('Service seconds', item.service_seconds, (value) => editCase({ service_seconds: value ?? 0,
            observed_ttft_ms: null, observed_tpot_ms: null }))}
          {num('User tokens', item.user_tokens, (value) => editCase({ user_tokens: value ?? 0 }), '1')}
          {num('History and retrieved context tokens', item.history_tokens + item.retrieval_tokens,
            (value) => editCase({ history_tokens: value ?? 0, retrieval_tokens: 0 }), '1')}
          {num('Reserved output tokens', item.generation_tokens, (value) => editCase({ generation_tokens: value ?? 0 }), '1')}
        </div>
        <Button disabled={estate.workloads.length === 1} onClick={() =>
          onChange({ ...estate, workloads: estate.workloads.filter((_, i) => i !== index) })}>Remove workload</Button>
      </details>;
    })}
    <div className="topology-actions">
      <Button startIcon={<Plus size={16} />} disabled={estate.workloads.length >= 30} onClick={() =>
        onChange({ ...estate, workloads: [...estate.workloads, newWorkload(nextName(estate.workloads.map((item) => item.name), 'Workload'), estate.pools[0].name)] })}>
        Add workload
      </Button>
      <Button startIcon={<Plus size={16} />} disabled={estate.pools.length >= 20} onClick={() =>
        onChange({ ...estate, pools: [...estate.pools, newPool(nextName(estate.pools.map((item) => item.name), 'Pool'))] })}>Add pool</Button>
      <Button onClick={() => onChange(null)}>Disable estate planning</Button>
    </div>
    <SupportingEditor value={estate} update={(value) => onChange({ ...estate, ...value })} />
  </section>;
}

const topologyLabels: Record<string, string> = {
  central: 'Central hub', two_hub: 'Two-hub active-active', sovereign: 'Sovereign sites',
};

export function EstateSummary({ result, step }: { result: EstateResult; step: number }) {
  return <section className="glass-panel panel-body assessment-panel">
    <h2>{step === 3 ? 'Workload estate demand' : step === 6 ? 'GPU pools and supporting platform' : 'Estate cost and regional placement'}</h2>
    {step === 3 && <div className="table-scroll"><table>
      <thead><tr><th>Workload</th><th>Driver</th><th>Low / expected / peak calls/s</th><th>Source</th></tr></thead>
      <tbody>{result.workloads.map((workload) => <tr key={workload.name}><th scope="row">{workload.name}</th>
        <td>{workload.driver_type === 'fixed_estate' ? 'Fixed estate' : 'Per user'}</td>
        <td>{workload.profiles.map((item) => formatNumber(item.burst_calls_per_second, 3)).join(' / ')}</td>
        <td>{workload.citation ?? 'Planning assumption'}
          {workload.evidence && <details><summary>View linked sources</summary>
            <ul>{Object.entries(workload.evidence).map(([path, entry]) => <li key={path}>
              {path.replaceAll('_', ' ')} · {entry.status}
              {entry.sources.map((source, index) => <blockquote key={index}>
                {source.file_name} · {Object.entries(source.locator).filter(([key]) => key !== 'bbox')
                  .map(([key, value]) => `${key} ${String(value)}`).join(' · ')}
                {source.excerpt && <p>{source.excerpt}</p>}
              </blockquote>)}
            </li>)}</ul>
          </details>}
        </td>
      </tr>)}</tbody>
    </table></div>}
    {step === 6 && <>
      <div className="table-scroll"><table><thead><tr><th>Peak pool</th><th>Nodes</th><th>GPUs</th>
        <th>Resident GiB/node</th><th>KV GiB/pool</th><th>Cost/month</th></tr></thead>
        <tbody>{result.cases.peak.map((pool) => <tr key={pool.pool}><th scope="row">{pool.pool}</th>
          <td>{pool.nodes}</td><td>{pool.gpus}</td><td>{formatNumber(pool.resident_gib_per_node)}</td>
          <td>{formatNumber(pool.pool_kv_gib)}</td><td>{currency(pool.monthly_usd)}</td>
        </tr>)}</tbody>
      </table></div>
      <p>Supporting platform · {formatNumber(result.platform.vcpu)} vCPU · {formatNumber(result.platform.ram_gib)} GiB RAM ·
        {' '}{formatNumber(result.platform.block_tib)} TiB block · {formatNumber(result.platform.object_tib)} TiB object storage.</p>
      {!!result.platform_services?.length && <div className="table-scroll"><table>
        <thead><tr><th>Platform service</th><th>Replicas</th><th>vCPU</th><th>GiB RAM</th><th>TiB block</th><th>Cost/month</th></tr></thead>
        <tbody>{result.platform_services.map((service) => <tr key={service.name}><th scope="row">{service.name}</th>
          <td>{service.replicas}</td><td>{formatNumber(service.vcpu)}</td><td>{formatNumber(service.ram_gib)}</td>
          <td>{formatNumber(service.block_tib, 4)}</td><td>{currency(service.monthly_usd)}</td>
        </tr>)}</tbody>
      </table></div>}
    </>}
    {step === 8 && <>
      <p>Peak monthly GPU and platform cost <strong>{currency(result.peak_combined_monthly_usd)}</strong>.
        GPU capacity adds an average <strong>{currency(result.marginal_gpu_usd_per_user)}</strong> per additional user per month over the selected range.</p>
      {result.marginal_combined_usd_per_user != null && <p>
        GPU and platform capacity together add <strong>{currency(result.marginal_combined_usd_per_user)}</strong> per additional user per month.
      </p>}
      {result.capacity_steps.length > 0 && <div className="table-scroll"><table>
        <thead><tr><th>Active users</th><th>Capacity added</th><th>GPU cost/month</th></tr></thead>
        <tbody>{result.capacity_steps.map((point) => <tr key={point.users}><th scope="row">{point.users}</th>
          <td>{[...Object.entries(point.nodes_added), ...Object.entries(point.service_replicas_added ?? {})]
            .map(([name, count]) => `${name} +${count}`).join(', ')}</td>
          <td>{currency(point.monthly_usd)}</td>
        </tr>)}</tbody>
      </table></div>}
      {result.topologies.map((option) => <p key={option.kind}><strong>{topologyLabels[option.kind]}</strong> · {option.status} · {currency(option.annual_usd)}/year
        {option.sites.map((site) => <span className="estate-site" key={site.region}>{site.region} · {site.status}
          {site.policy_source && ` · ${site.policy_source}`}</span>)}</p>)}
      {result.cloud_vs_kit && <p>Kit payback month <strong>{result.cloud_vs_kit.kit_payback_month ?? 'Beyond 36 months'}</strong>.
        36-month cloud {currency(result.cloud_vs_kit.series.at(-1)?.cloud_usd)} · kit {currency(result.cloud_vs_kit.series.at(-1)?.kit_usd)}.</p>}
    </>}
  </section>;
}
