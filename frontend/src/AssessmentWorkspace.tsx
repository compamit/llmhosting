import { lazy, Suspense, useEffect, useState } from 'react';
import type { ChangeEvent, FormEvent, ReactNode } from 'react';
import { Alert, Button, Checkbox, Chip, FormControlLabel, TextField } from '@mui/material';
import { ArrowRight, Box, Download, Layers3, Plus, ShieldCheck, UploadCloud } from 'lucide-react';
import { describeError, jsonPost, request } from './api';
import { GraphRecommendationSummary, WorkloadEvidence } from './WorkloadEvidence';
import type { GraphRecommendation } from './WorkloadEvidence';
import type { Version, Workspace } from './api';
import { currency, formatNumber, gateNames, labels, startingInputs } from './assessmentModel';
import type { Assessment, Benchmark, DemandCase, Mode, PlanInputs, Price, Readiness, Result } from './assessmentModel';

const Cluster3DView = lazy(() => import('./components/Cluster3DView'));
const ScenarioDiffView = lazy(() => import('./components/ScenarioDiffView'));

type NumericOptions = { min?: number; max?: number; step?: number | string };

function Numeric({ label, value, onChange, min = 0, max, step = 'any' }: NumericOptions & {
  label: string; value: number | null; onChange: (value: number | null) => void;
}) {
  return <TextField size="small" type="number" label={label} value={value ?? ''}
    onChange={(event) => onChange(event.target.value === '' ? null : Number(event.target.value))}
    slotProps={{ htmlInput: { min, max, step } }} />;
}

function Selection({ label, value, onChange, children }: {
  label: string; value: string; onChange: (value: string) => void; children: ReactNode;
}) {
  return <label className="assessment-select"><span>{label}</span>
    <select value={value} onChange={(event) => onChange(event.target.value)}>{children}</select>
  </label>;
}

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return <section className="glass-panel panel-body assessment-panel"><h2>{title}</h2>{children}</section>;
}

function DemandTable({ result }: { result: Result }) {
  return <div className="table-scroll"><table><thead><tr>
    <th>Scenario</th><th>Burst calls/s</th><th>In flight</th><th>Context tokens</th><th>RPM</th><th>TPM</th>
  </tr></thead><tbody>{result.cases.map((item) => <tr key={item.name}>
    <th scope="row">{item.name}</th><td>{formatNumber(item.burst_calls_per_second, 3)}</td>
    <td>{formatNumber(item.burst_in_flight, 0)}</td><td>{formatNumber(item.context_tokens, 0)}</td>
    <td>{formatNumber(item.requests_per_minute, 0)}</td><td>{formatNumber(item.tokens_per_minute, 0)}</td>
  </tr>)}</tbody></table></div>;
}

function Topology({ result, mode }: { result: Result; mode: Mode }) {
  const [view, setView] = useState<'2D' | 'Isometric'>('2D');
  const [selected, setSelected] = useState(0);
  const nodes = [
    { name: 'Enterprise traffic', detail: `Peak ${formatNumber(result.cases[2]?.burst_calls_per_second, 3)} model calls/s` },
    { name: 'Gateway and routing', detail: `${formatNumber(result.cases[2]?.tokens_per_minute, 0)} peak estimated TPM` },
    { name: mode === 'managed_api' ? 'Managed model API' : 'Inference deployment',
      detail: mode === 'managed_api' ? `${result.sizing.planned_replicas} estimated capacity units` :
        `${result.sizing.total_gpus} GPUs across ${result.sizing.planned_replicas} replicas` },
    ...result.components.map((item) => ({
      name: item.name, detail: `${formatNumber(item.quantity)} ${item.unit} · ${currency(item.monthly_usd)} per unit/month`,
    })),
  ];
  return <div>
    <div className="topology-actions" aria-label="Topology view">
      <Button aria-pressed={view === '2D'} onClick={() => setView('2D')}>2D Blueprint</Button>
      <Button startIcon={<Layers3 size={16} />} aria-pressed={view === 'Isometric'}
        onClick={() => setView('Isometric')}>Isometric topology</Button>
    </div>
    {view === 'Isometric' ? <Suspense fallback={<p role="status">Loading topology…</p>}>
      <Cluster3DView result={result} mode={mode} />
    </Suspense> : <>
    <div className="topology-grid">
      {nodes.map((node, index) => <button type="button" key={`${node.name}-${index}`}
        aria-pressed={selected === index} className="topology-node" onClick={() => setSelected(index)}>
        <Box size={22} /><span>{node.name}</span>
      </button>)}
    </div>
    <div className="topology-detail"><strong>{nodes[selected]?.name}</strong><span>{nodes[selected]?.detail}</span></div>
    </>}
  </div>;
}

function Sizing({ result, inputs }: { result: Result; inputs: PlanInputs }) {
  const peak = result.cases.at(-1);
  return <div className="assessment-columns">
    <Panel title="Deployment topology"><Topology result={result} mode={inputs.mode} /></Panel>
    <Panel title="Sizing and bill of materials">
      <div className="table-scroll"><table><tbody>
        <tr><th scope="row">Placement</th><td>{labels[inputs.mode]}</td></tr>
        <tr><th scope="row">Model and precision</th><td>{inputs.model_id} · {inputs.precision}</td></tr>
        <tr><th scope="row">SKU and region</th><td>{inputs.sku} · {inputs.region}</td></tr>
        <tr><th scope="row">Active / failover</th>
          <td>{result.sizing.active_replicas} / {result.sizing.planned_replicas - result.sizing.active_replicas}</td></tr>
        {inputs.mode !== 'managed_api' && <>
          <tr><th scope="row">GPUs per replica / total</th><td>{result.sizing.gpus_per_replica} / {result.sizing.total_gpus}</td></tr>
          <tr><th scope="row">Peak KV cache per replica</th><td>{formatNumber(peak?.infrastructure.kv_cache_gib)} GiB</td></tr>
          <tr><th scope="row">Peak host vCPU / RAM</th><td>{formatNumber(peak?.infrastructure.planned_host_vcpu)} /
            {' '}{formatNumber(peak?.infrastructure.planned_host_ram_gib)} GiB</td></tr>
        </>}
        {result.components.map((item, index) => <tr key={`${item.name}-${index}`}>
          <th scope="row">{item.name}</th><td>{formatNumber(item.quantity)} {item.unit} · {currency(item.monthly_usd * item.quantity)}/mo</td>
        </tr>)}
      </tbody></table></div>
    </Panel>
  </div>;
}

function AssessmentEditor({ step, draft, setDraft, saved, onSave, busy, readOnly }: {
  step: number; draft: PlanInputs; setDraft: (value: PlanInputs) => void; saved: Assessment | undefined;
  onSave: (event: FormEvent) => void; busy: boolean; readOnly: boolean;
}) {
  const [caseIndex, setCaseIndex] = useState(1);
  const selected = draft.cases[caseIndex];
  const set = <K extends keyof PlanInputs>(key: K, value: PlanInputs[K]) => setDraft({ ...draft, [key]: value });
  const str = (key: 'task' | 'model_id' | 'runtime' | 'precision' | 'sku' | 'region' | 'provider', label: string) =>
    <TextField size="small" required label={label} value={draft[key]} onChange={(e) => set(key, e.target.value)} />;
  const num = (key: { [K in keyof PlanInputs]: PlanInputs[K] extends number ? K : never }[keyof PlanInputs],
    label: string, options?: NumericOptions) =>
    <Numeric label={label} value={draft[key]} onChange={(value) => set(key, value ?? 0)} {...options} />;
  type DemandKey = Exclude<keyof DemandCase, 'name'>;
  const caseNum = (key: DemandKey, label: string, options?: NumericOptions) =>
    <Numeric label={label} value={selected[key]} {...options} onChange={(value) => set('cases',
      draft.cases.map((item, index) => index === caseIndex ? { ...item, [key]: value ?? 0 } : item))} />;
  const result = saved?.plan?.result;
  return <>
    <form onSubmit={onSave}>
      <fieldset className="assessment-fields" disabled={readOnly || !!saved?.approval || busy}>
        {step === 3 && <Panel title="Workload and demand assumptions">
          {!saved?.plan && <Alert severity="info">Starter estimates are provided for planning. Use your workload evidence to revise them.</Alert>}
          <div className="assessment-form">{str('task', 'Business task')}
            <Selection label="Demand scenario" value={String(caseIndex)} onChange={(value) => setCaseIndex(Number(value))}>
              <option value="0">Low</option><option value="1">Expected</option><option value="2">Peak</option>
            </Selection>
            {caseNum('active_users', 'Active users', { min: 1, step: 1 })}
            {caseNum('interval_seconds', 'Observation window (seconds)', { min: 1, step: 1 })}
            {caseNum('turns_per_user', 'Turns per active user', { min: .001 })}
            {caseNum('calls_per_turn', 'Model calls per turn', { min: .001 })}
            {caseNum('cache_hit_rate', 'Semantic cache hit fraction', { max: .999 })}
            {caseNum('service_seconds', 'Mean service time (seconds)', { min: .01 })}
            {caseNum('burst_multiplier', 'Burst multiplier', { min: 1 })}
            {caseNum('system_tokens', 'System tokens', { step: 1 })}
            {caseNum('user_tokens', 'User input tokens', { min: 1, step: 1 })}
            {caseNum('tool_tokens', 'Tool and schema tokens', { step: 1 })}
            {caseNum('history_tokens', 'Conversation history tokens', { step: 1 })}
            {caseNum('retrieval_tokens', 'Retrieved context tokens', { step: 1 })}
            {caseNum('generation_tokens', 'Generation reserve tokens', { min: 1, step: 1 })}
          </div>
        </Panel>}
        {step === 4 && <div className="assessment-columns">
          <Panel title="Deployment constraints">
            <div className="assessment-form">{str('region', 'Permitted processing region')}
              {num('model_context', 'Maximum model context (tokens)', { min: 16, step: 1 })}
            </div>
            <FormControlLabel label="Data processing and residency policy confirmed"
              control={<Checkbox checked={draft.data_policy_confirmed} onChange={(e) => set('data_policy_confirmed', e.target.checked)} />} />
          </Panel>
          <Panel title="Service objectives">
            <div className="assessment-form">
              {num('ttft_slo_ms', 'p95 time to first token (ms)', { min: 1 })}
              {num('tpot_slo_ms', 'p95 time per output token (ms)', { min: 1 })}
              {num('replicas_per_failure_domain', 'Replicas lost in target outage', { min: 1, step: 1 })}
              {num('task_success_rate', 'Successful task fraction', { min: .001, max: 1 })}
            </div>
          </Panel>
        </div>}
        {step === 5 && <Panel title="Model and deployment candidate">
          <div className="assessment-form">
            <Selection label="Deployment mode" value={draft.mode} onChange={(value) => set('mode', value as Mode)}>
              {Object.entries(labels).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
            </Selection>
            {str('model_id', 'Model ID or revision')}{str('runtime', 'Serving runtime')}
            {str('precision', 'Precision or quantization')}{str('sku', 'Hardware or API SKU')}
            {str('provider', 'Provider')}{str('region', 'Deployment region')}
          </div>
          <FormControlLabel label="Model rights, region and deployment availability confirmed"
            control={<Checkbox checked={draft.availability_confirmed} onChange={(e) => set('availability_confirmed', e.target.checked)} />} />
        </Panel>}
        {step === 6 && <>
          <Panel title="Capacity and planning prices">
            <div className="assessment-form">
              {num('estimated_calls_per_replica_second', 'Estimated calls/s per replica or API unit', { min: .001 })}
              {num('failover_replicas', 'Failover replicas or API units', { step: 1 })}
              {num('active_hours_per_month', 'Active workload hours/month', { min: 1, max: 744 })}
              {draft.mode === 'managed_api' ? <>
                <Numeric label="Input USD per million tokens" value={draft.input_usd_per_million} onChange={(v) => set('input_usd_per_million', v)} />
                <Numeric label="Output USD per million tokens" value={draft.output_usd_per_million} onChange={(v) => set('output_usd_per_million', v)} />
              </> : <>
                {num('parameters_b', 'Total model parameters (billions)', { min: .001 })}
                {num('weight_bits', 'Average bits per weight', { min: 1, max: 32 })}
                {num('gpu_memory_gib', 'Memory per GPU (GiB)', { min: 1 })}
                {num('kv_bytes_per_token', 'KV cache bytes per token', { min: 1, step: 1 })}
                {num('runtime_gib', 'Runtime allocations per replica (GiB)')}
                {num('headroom_fraction', 'GPU VRAM headroom fraction', { min: .05, max: .6 })}
                {num('cpu_seconds_per_call', 'Host CPU seconds per model call')}
                {num('ram_gib_per_replica', 'Host RAM per replica (GiB)')}
                {num('gpu_billed_hours_per_month', 'Billed GPU hours/month', { min: 1, max: 744 })}
                <Numeric label="USD per GPU-hour" value={draft.gpu_usd_per_hour} onChange={(v) => set('gpu_usd_per_hour', v)} />
              </>}
              {num('month_one_adoption', 'Month-one adoption fraction', { min: .001, max: 1 })}
              {num('ramp_months', 'Months to full adoption', { min: 1, max: 36, step: 1 })}
              {num('one_time_usd', 'One-time deployment cost (USD)')}
            </div>
          </Panel>
          <Panel title="Supporting pipeline components">
            <p>Record the planned footprint and cost for ingestion, search, storage, cache, guardrails, gateway, and observability.</p>
            {draft.components.map((item, index) => <div className="assessment-form component-row" key={index}>
              <TextField size="small" label={`Component ${index + 1}`} value={item.name} required
                onChange={(e) => set('components', draft.components.map((other, i) => i === index ? { ...item, name: e.target.value } : other))} />
              <TextField size="small" label="Unit" value={item.unit} required
                onChange={(e) => set('components', draft.components.map((other, i) => i === index ? { ...item, unit: e.target.value } : other))} />
              <Numeric label="Quantity" min={.001} value={item.quantity}
                onChange={(value) => set('components', draft.components.map((other, i) => i === index ? { ...item, quantity: value ?? 0 } : other))} />
              <Numeric label="USD per unit/month" value={item.monthly_usd}
                onChange={(value) => set('components', draft.components.map((other, i) => i === index ? { ...item, monthly_usd: value ?? 0 } : other))} />
              <Button onClick={() => set('components', draft.components.filter((_, i) => i !== index))}>Remove component</Button>
            </div>)}
            <Button startIcon={<Plus size={16} />} onClick={() => set('components',
              [...draft.components, { name: '', quantity: 1, unit: 'component', monthly_usd: 0 }])}>Add component</Button>
          </Panel>
        </>}
      </fieldset>
      {!readOnly && !saved?.approval && <div className="stage-footer">
        <Button className="primary-action" variant="contained" endIcon={<ArrowRight size={17} />}
          type="submit" disabled={busy}>Calculate and save scenario</Button>
      </div>}
    </form>
    {result && step === 3 && <Panel title="Saved demand ranges"><DemandTable result={result} /></Panel>}
    {result && step === 6 && <Sizing result={result} inputs={saved!.plan!.inputs} />}
  </>;
}

function ReadinessControls({ endpoint, version, saved, readOnly, admin, step, versions, onApproval, comparisonOnly }: {
  endpoint: string; version: Version; saved: Assessment; readOnly: boolean; admin: boolean; step: number;
  versions: Version[]; onApproval: () => void; comparisonOnly?: boolean;
}) {
  const [benchmarks, setBenchmarks] = useState<Benchmark[]>([]);
  const [prices, setPrices] = useState<Price[]>([]);
  const [members, setMembers] = useState<{ id: string; username: string }[]>([]);
  const [benchmark, setBenchmark] = useState('');
  const [price, setPrice] = useState('');
  const [owner, setOwner] = useState('');
  const [team, setTeam] = useState('');
  const [comparisonId, setComparisonId] = useState('');
  const [exportFormat, setExportFormat] = useState('md');
  const [comparison, setComparison] = useState<Assessment>();
  const [readiness, setReadiness] = useState<Readiness>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [addingPrice, setAddingPrice] = useState(false);
  const plan = saved.plan!;
  const prefix = `${endpoint}/versions/${version.id}`;
  const locked = !!saved.approval;
  const reload = async () => {
    const [b, p, m] = await Promise.all([
      request<Benchmark[]>(`${endpoint}/benchmarks`), request<Price[]>(`${endpoint}/price-snapshots`),
      request<{ id: string; username: string }[]>(`${endpoint}/members`),
    ]);
    setBenchmarks(b); setPrices(p); setMembers(m);
  };
  useEffect(() => { reload().catch((e) => setError(describeError(e))); }, [endpoint]);
  useEffect(() => {
    let active = true;
    if (saved.approval) { setReadiness(saved.approval.checklist); return; }
    setReadiness(undefined);
    const values = new URLSearchParams();
    if (benchmark) values.set('benchmark_id', benchmark);
    if (price) values.set('price_snapshot_id', price);
    if (owner) values.set('owner_id', owner);
    if (team) values.set('owner_team', team);
    request<Readiness>(`${prefix}/readiness?${values}`)
      .then((value) => { if (active) setReadiness(value); }, (e) => { if (active) setError(describeError(e)); });
    return () => { active = false; };
  }, [prefix, plan.revision, benchmark, price, owner, team, saved.approval]);
  useEffect(() => {
    let active = true;
    setComparison(undefined);
    if (!comparisonId) return;
    request<Assessment>(`${endpoint}/versions/${comparisonId}/assessment`)
      .then((value) => { if (active) setComparison(value); }, (e) => { if (active) setError(describeError(e)); });
    return () => { active = false; };
  }, [endpoint, comparisonId]);

  async function importBenchmark(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]; event.target.value = '';
    if (!file) return;
    setBusy(true); setError('');
    try {
      if (file.size > 2 * 1024 * 1024) throw new Error('Benchmark JSON exceeds 2 MB');
      const item = await request<{ id: string }>(`${endpoint}/benchmarks`, jsonPost(JSON.parse(await file.text())));
      await reload(); setBenchmark(item.id);
    } catch (e) { setError(describeError(e)); } finally { setBusy(false); }
  }

  function downloadBenchmarkTemplate() {
    const inputs = plan.inputs;
    const template = {
      model_id: inputs.model_id, runtime: inputs.runtime, precision: inputs.precision, sku: inputs.sku,
      provider: inputs.provider, region: inputs.region, source: '',
      tested_replicas: plan.result.sizing.planned_replicas, gpus_per_replica: plan.result.sizing.gpus_per_replica,
      measurements: ['steady', 'burst', ...(inputs.mode === 'managed_endpoint' ? ['cold_start'] : []), 'failover']
        .map((scenario) => ({
          scenario, observed_calls_per_second: null, sustained_calls_per_second: null,
          p95_ttft_ms: null, p95_tpot_ms: null, max_in_flight: null, max_context_tokens: null,
          tested_input_tokens: null, tested_output_tokens: null, sample_requests: null,
          failed_replicas: scenario === 'failover' ? inputs.replicas_per_failure_domain : 0,
          oom_errors: null, error_rate: null,
        })),
    };
    const url = URL.createObjectURL(new Blob([JSON.stringify(template, null, 2)], { type: 'application/json' }));
    const link = document.createElement('a'); link.href = url; link.download = 'benchmark-template.json'; link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
  }

  async function importPrice(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError('');
    const data = new FormData(event.currentTarget);
    const number = (key: string) => data.get(key) ? Number(data.get(key)) : null;
    try {
      const item = await request<{ id: string }>(`${endpoint}/price-snapshots`, jsonPost({
        provider: plan.inputs.provider, region: plan.inputs.region, sku: plan.inputs.sku,
        source: data.get('source'), expires_at: new Date(String(data.get('expiry'))).toISOString(),
        input_usd_per_million: number('input'), output_usd_per_million: number('output'),
        gpu_usd_per_hour: number('gpu'),
      }));
      await reload(); setPrice(item.id); setAddingPrice(false);
    } catch (e) { setError(describeError(e)); } finally { setBusy(false); }
  }

  async function fetchAzurePrice(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError('');
    const data = new FormData(event.currentTarget);
    try {
      const item = await request<{ id: string }>(`${endpoint}/price-snapshots/azure-retail`, jsonPost({
        sku: plan.inputs.sku, region: plan.inputs.region, meter_id: data.get('meter'),
        gpus_per_vm: Number(data.get('gpus')),
      }));
      await reload(); setPrice(item.id); setAddingPrice(false);
    } catch (e) { setError(describeError(e)); } finally { setBusy(false); }
  }

  async function approve() {
    setBusy(true); setError('');
    try {
      await request(`${prefix}/approval`, jsonPost({
        assessment_revision: plan.revision, benchmark_id: benchmark, price_snapshot_id: price,
        operational_owner_user_id: owner, operational_owner_team: team,
      }));
      onApproval();
    } catch (e) { setError(describeError(e)); } finally { setBusy(false); }
  }

  const result = readiness?.priced_result ?? plan.result;
  const expected = result.cases.find((item) => item.name === 'expected');
  const otherResult = comparison?.approval?.checklist.priced_result ?? comparison?.plan?.result;
  const otherExpected = otherResult?.cases.find((item) => item.name === 'expected');
  const currentCost = expected?.monthly_usd;
  const otherCost = otherExpected?.monthly_usd;
  const gatesPassed = Object.values(readiness?.gates ?? {}).filter(Boolean).length;
  const selectedBenchmark = saved.approval?.checklist.measurements ?? readiness?.measurements ?? [];
  useEffect(() => {
    if (readiness) window.dispatchEvent(new CustomEvent('assessment-readiness', {
      detail: { version: version.id, readiness },
    }));
  }, [readiness, version.id, gatesPassed]);

  const scenarioPicker = <Selection label="Compare with scenario" value={comparisonId} onChange={setComparisonId}>
    <option value="">Select another scenario</option>
    {versions.filter((item) => item.id !== version.id).map((item) =>
      <option key={item.id} value={item.id}>{item.versionLabel}</option>)}
  </Selection>;
  if (comparisonOnly) return <>
    {error && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
    {scenarioPicker}
    {comparison && !comparison.plan && <Alert severity="info">Save an assessment in {comparison.label} to compare it.</Alert>}
    {comparison?.plan?.stale && <Alert severity="warning">The comparison scenario uses an older evidence or intake revision.</Alert>}
    <Suspense fallback={<p role="status">Loading scenario comparison…</p>}>
      <ScenarioDiffView result={result} other={otherResult} label={version.versionLabel} otherLabel={comparison?.label}
        inputs={plan.inputs} otherInputs={comparison?.plan?.inputs}
        burst={selectedBenchmark.find((item) => item.scenario === 'burst')?.p95_ttft_ms}
        otherBurst={comparison?.approval?.checklist.measurements.find((item) => item.scenario === 'burst')?.p95_ttft_ms}
        gatesPassed={gatesPassed}
        otherGatesPassed={comparison?.approval ? Object.values(comparison.approval.checklist.gates).filter(Boolean).length : undefined} />
    </Suspense>
  </>;

  return <>
    {error && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
    {step === 7 ? <>
      <Panel title="Benchmark evidence and workload coverage">
        <div className="assessment-form">
          <Selection label="Benchmark import" value={benchmark} onChange={setBenchmark}>
            <option value="">Select benchmark evidence</option>
            {benchmarks.map((item) => <option key={item.id} value={item.id}>
              {item.model_id} · {item.sku} · {item.source}
            </option>)}
          </Selection>
          {!readOnly && !locked && <Button component="label" startIcon={<UploadCloud size={16} />} disabled={busy}>
            Import benchmark JSON<input hidden type="file" accept=".json,application/json"
              aria-label="Import benchmark JSON" onChange={importBenchmark} />
          </Button>}
          <Button startIcon={<Download size={16} />} onClick={downloadBenchmarkTemplate}>Download measurement template</Button>
        </div>
        <p>Review measured steady-state, burst, cold-start, and failover runs against the selected scenario and SLOs.</p>
        <DemandTable result={plan.result} />
      </Panel>
      <div className="stress-grid">
        {['steady', 'burst', 'cold_start', 'failover'].map((scenario) => {
          const metric = selectedBenchmark.find((item) => item.scenario === scenario);
          return <Panel key={scenario} title={scenario === 'cold_start' ? 'Cold start' : scenario.replace(/^./, (c) => c.toUpperCase())}>
            {metric ? <>
              <Chip label={readiness?.scenarios[scenario] ? 'Meets targets' : 'Below target or incompatible'}
                color={readiness?.scenarios[scenario] ? 'success' : 'warning'} size="small" />
              <div className="metric-row"><span>p95 TTFT</span><strong>{formatNumber(metric.p95_ttft_ms)} ms</strong></div>
              <div className="metric-row"><span>p95 TPOT</span><strong>{formatNumber(metric.p95_tpot_ms)} ms/token</strong></div>
              <div className="metric-row"><span>Sustained throughput</span><strong>{formatNumber(metric.sustained_calls_per_second, 3)} calls/s</strong></div>
              <div className="metric-row"><span>Replicas lost</span><strong>{metric.failed_replicas}</strong></div>
            </> : <p className="empty">No measurement for this scenario.</p>}
          </Panel>;
        })}
      </div>
    </> : <>
      <div className="kpi-grid">
        <Panel title="Expected monthly TCO"><strong>{currency(currentCost)}</strong></Panel>
        <Panel title="Cost per successful task"><strong>{currency(expected?.cost_per_successful_task, 6)}</strong></Panel>
        <Panel title="p95 burst TTFT"><strong>{formatNumber(selectedBenchmark.find((item) => item.scenario === 'burst')?.p95_ttft_ms)} ms</strong></Panel>
        <Panel title="Production readiness"><strong>{gatesPassed}/4 gates</strong></Panel>
      </div>
      <div className="assessment-columns">
        <Panel title="Scenario diff and lifecycle cost">
          {scenarioPicker}
          {comparison && !comparison.plan && <Alert severity="info">Save an assessment in {comparison.label} to compare it.</Alert>}
          <CostCurve first={expected?.cumulative_usd} second={otherExpected?.cumulative_usd}
            firstLabel={version.versionLabel} secondLabel={comparison?.label} />
          <div className="table-scroll"><table><thead><tr><th>Measure</th><th>{version.versionLabel}</th>
            {comparison && <th>{comparison.label}</th>}</tr></thead><tbody>
            <tr><th scope="row">Expected monthly cost</th><td>{currency(currentCost)}</td>{comparison && <td>{currency(otherCost)}</td>}</tr>
            <tr><th scope="row">Three-year cumulative cost</th><td>{currency(expected?.cumulative_usd?.at(-1))}</td>
              {comparison && <td>{currency(otherExpected?.cumulative_usd?.at(-1))}</td>}</tr>
            <tr><th scope="row">GPU count</th><td>{result.sizing.total_gpus}</td>
              {comparison && <td>{otherResult?.sizing.total_gpus ?? '—'}</td>}</tr>
            <tr><th scope="row">Estimated monthly range</th><td>{result.monthly_cost_range_usd?.map((value) => currency(value)).join(' – ') ?? 'Unavailable'}</td>
              {comparison && <td>{otherResult?.monthly_cost_range_usd?.map((value) => currency(value)).join(' – ') ?? 'Unavailable'}</td>}</tr>
          </tbody></table></div>
          {typeof currentCost === 'number' && typeof otherCost === 'number' &&
            <p>Expected monthly difference ({version.versionLabel} − {comparison?.label}): {currency(currentCost - otherCost)}.</p>}
          <div className="topology-actions">
            <Selection label="Export format" value={exportFormat} onChange={setExportFormat}>
              <option value="md">Markdown</option><option value="docx">Word</option><option value="pdf">PDF</option>
            </Selection>
            <Button component="a" href={`${prefix}/export?format=${exportFormat}${comparison?.plan ? `&compare_to=${comparisonId}` : ''}${price && readiness?.gates.current_price ? `&price_snapshot_id=${price}` : ''}`}
              startIcon={<Download size={17} />} variant="outlined">Export {comparison?.plan ? 'comparison' : 'proposal'} (.{exportFormat})</Button>
          </div>
        </Panel>
        <Panel title="Production readiness and sign-off">
          {locked ? <Alert severity="success">Approved · operational owner: {saved.approval?.owner_team}</Alert> :
            <div className="assessment-form">
              <Selection label="Approval benchmark" value={benchmark} onChange={setBenchmark}>
                <option value="">Select measured benchmark</option>
                {benchmarks.map((item) => <option key={item.id} value={item.id}>{item.model_id} · {item.sku} · {item.source}</option>)}
              </Selection>
              <Selection label="Price snapshot" value={price} onChange={setPrice}>
                <option value="">Select a price snapshot</option>
                {prices.map((item) => <option key={item.id} value={item.id}>{item.provider} · {item.sku} · {item.source}</option>)}
              </Selection>
              <Selection label="Operational owner" value={owner} onChange={setOwner}>
                <option value="">Select an active member</option>
                {members.map((item) => <option key={item.id} value={item.id}>{item.username}</option>)}
              </Selection>
              <TextField label="Operational team" size="small" value={team} inputProps={{ maxLength: 120 }} onChange={(e) => setTeam(e.target.value)} />
              {!readOnly && <Button onClick={() => setAddingPrice(!addingPrice)}>{addingPrice ? 'Cancel price import' : 'Record price snapshot'}</Button>}
            </div>}
          {addingPrice && !locked && <form className="assessment-form component-row" onSubmit={importPrice}>
            <TextField size="small" required name="source" label="Provider quote or pricing source" />
            <TextField size="small" required name="expiry" label="Price expiry (local time)" type="datetime-local"
              slotProps={{ inputLabel: { shrink: true } }} />
            {plan.inputs.mode === 'managed_api' ? <>
              <TextField size="small" required name="input" label="Input USD per million tokens" type="number" inputProps={{ min: 0, step: 'any' }} />
              <TextField size="small" required name="output" label="Output USD per million tokens" type="number" inputProps={{ min: 0, step: 'any' }} />
            </> : <TextField size="small" required name="gpu" label="USD per GPU-hour" type="number" inputProps={{ min: 0, step: 'any' }} />}
            <Button type="submit" variant="outlined" disabled={busy}>Save price snapshot</Button>
          </form>}
          {addingPrice && !locked && plan.inputs.provider === 'Azure' && plan.inputs.mode !== 'managed_api' &&
            <form className="assessment-form component-row" onSubmit={fetchAzurePrice}>
              <TextField size="small" required name="meter" label="Azure Retail meter ID" />
              <TextField size="small" required name="gpus" label="GPUs per Azure VM" type="number"
                inputProps={{ min: 1, max: 16, step: 1 }} />
              <Button type="submit" variant="outlined" disabled={busy}>Fetch Azure retail price</Button>
            </form>}
          <ul className="gate-list">{Object.entries(gateNames).map(([key, name]) => <li key={key}>
            <span>{name}</span><Chip label={readiness?.gates[key] ? 'Passed' : 'Pending'}
              color={readiness?.gates[key] ? 'success' : 'warning'} size="small" />
          </li>)}</ul>
          {admin && !locked && <Button className="primary-action" variant="contained" startIcon={<ShieldCheck size={17} />}
            disabled={busy || !readiness?.ready} onClick={approve}>Approve for production</Button>}
        </Panel>
      </div>
    </>}
  </>;
}

function CostCurve({ first, second, firstLabel, secondLabel }: {
  first?: number[]; second?: number[]; firstLabel: string; secondLabel?: string;
}) {
  if (!first) return <p className="empty">Enter planning prices or link a current price snapshot to show cumulative cost.</p>;
  const a = first.slice(0, 12), b = second?.slice(0, 12) ?? [];
  const maximum = Math.max(1, ...a, ...b);
  return <div className="cost-chart" role="img" aria-label={`12-month cumulative cost, ${firstLabel}${secondLabel ? ` versus ${secondLabel}` : ''}`}>
    <div className="cost-scale">{currency(maximum)}</div>
    <div className="cost-bars">{a.map((amount, index) => <div className="cost-month" key={index}
      title={`Month ${index + 1}: ${currency(amount)}${b[index] === undefined ? '' : ` / ${currency(b[index])}`}`}>
      <i style={{ height: `${100 * amount / maximum}%` }} />
      {b[index] !== undefined && <i style={{ height: `${100 * b[index] / maximum}%` }} />}
    </div>)}</div>
    <div className="cost-legend"><span>{firstLabel} · months 1–12</span>{b.length > 0 && <span>{secondLabel}</span>}</div>
  </div>;
}

const headings: Record<number, [string, string]> = {
  3: ['Workload & Demand', 'Define the task, request pattern, and context budget for low, expected, and peak demand.'],
  4: ['Constraints & SLOs', 'Record the processing boundary and service objectives.'],
  5: ['Model Stack & Routing', 'Choose a deployment candidate and record its policy eligibility.'],
  6: ['Pipeline & Infrastructure Sizing', 'Size inference and supporting infrastructure using the saved demand assumptions.'],
  7: ['Load & Failure Validation', 'Compare measured benchmark scenarios with required capacity and latency.'],
  8: ['Lifecycle TCO & Approval', 'Compare deployment scenarios, export the proposal, and validate readiness.'],
};

export function AssessmentWorkspace({ workspace, version, versions, step, view }: {
  workspace: Workspace; version: Version; versions: Version[]; step: number; view?: 'topology' | 'diff';
}) {
  const endpoint = `/api/v1/workspaces/${workspace.id}`;
  const resource = `${endpoint}/versions/${version.id}/assessment`;
  const initial = () => startingInputs(String(version.dagState.step1?.desired_solution?.value ?? workspace.desiredSolution));
  const [draft, setDraft] = useState<PlanInputs>(initial);
  const [saved, setSaved] = useState<Assessment>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [selectedEvidence, setSelectedEvidence] = useState<Record<string, string>>({});
  const [modelAdvice, setModelAdvice] = useState<GraphRecommendation>();
  const [title, description] = view === 'topology'
    ? ['3D Topology', 'Inspect the infrastructure components in the saved deployment scenario.']
    : view === 'diff' ? ['Scenario Diff', 'Compare the saved scenarios using their available cost and performance evidence.']
    : headings[step];
  const readOnly = workspace.role === 'reader';
  const reload = async () => {
    const loaded = await request<Assessment>(resource);
    setSaved(loaded);
    if (loaded.plan) setDraft(loaded.plan.inputs);
  };
  useEffect(() => {
    let active = true;
    request<Assessment>(resource).then((value) => {
      if (active) { setSaved(value); if (value.plan) setDraft(value.plan.inputs); }
    }, (e) => { if (active) setError(describeError(e)); });
    return () => { active = false; };
  }, [resource]);
  useEffect(() => {
    if (step !== 5) return;
    const controller = new AbortController();
    request<{ graph_recommendation?: GraphRecommendation }>(`${endpoint}/versions/${version.id}/workload-proposal`,
      { signal: controller.signal })
      .then((record) => { if (!controller.signal.aborted) setModelAdvice(record.graph_recommendation); }, () => {});
    return () => controller.abort();
  }, [endpoint, step, version.id]);
  async function save(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError(''); setMessage('');
    try {
      const next = await request<Assessment>(resource, jsonPost({
        expected_revision: saved?.plan?.revision ?? 0, inputs: draft,
        selected_proposals: Object.values(selectedEvidence),
      }));
      setSaved(next); setSelectedEvidence({}); setMessage(`Calculated and saved revision ${next.plan?.revision}.`);
      window.dispatchEvent(new Event('assessment-saved'));
    } catch (e) { setError(describeError(e)); } finally { setBusy(false); }
  }
  return <section>
    <div className="page-heading"><div><h1>{!view && `${step}. `}{title}</h1><p>{description}</p></div>
      {saved?.approval && <Chip label="Approved" color="success" />}
    </div>
    {error && <Alert severity="error" onClose={() => setError('')}>{error}
      <Button onClick={() => { setError(''); reload().catch((e) => setError(describeError(e))); }}>Reload</Button>
    </Alert>}
    {message && step <= 6 && <Alert severity="success" onClose={() => setMessage('')}>{message}</Alert>}
    {saved?.plan?.stale && <Alert severity="warning">Evidence or intake changed. Recalculate the scenario before using the previous estimate.</Alert>}
    {step === 3 && saved && <WorkloadEvidence workspaceId={workspace.id} versionId={version.id} inputs={draft}
      onApply={(value, choices) => { setDraft(value); setSelectedEvidence((previous) => ({ ...previous, ...choices })); }}
      evidence={saved.plan?.workload_evidence} readOnly={readOnly || !!saved.approval} />}
    {step === 3 && Object.keys(selectedEvidence).length > 0 && <Button onClick={() => setSelectedEvidence({})}>
      Keep draft values and clear newly applied citation links
    </Button>}
    {step === 5 && modelAdvice && (modelAdvice.model_stack || modelAdvice.hosting_track) &&
      <Panel title="Model stack from enterprise evidence">
        <GraphRecommendationSummary suggested={modelAdvice} />
        {!readOnly && !saved?.approval && modelAdvice.hosting_track === 'self_hosted' && draft.mode !== 'self_hosted' &&
          <Button variant="outlined" onClick={() => setDraft({ ...draft, mode: 'self_hosted', availability_confirmed: false })}>
            Use self-managed hosting in draft
          </Button>}
      </Panel>}
    {saved ? (view === 'topology' ?
      saved.plan && !saved.plan.stale ? <Suspense fallback={<p role="status">Loading topology…</p>}>
        <Cluster3DView result={saved.plan.result} mode={saved.plan.inputs.mode} />
      </Suspense> : <Alert severity="info">Calculate and save a current sizing plan in Step 6 to view the topology.</Alert>
      : step <= 6 ?
      <AssessmentEditor step={step} draft={draft} setDraft={setDraft} saved={saved}
        onSave={save} busy={busy} readOnly={readOnly} /> :
      saved.plan && !saved.plan.stale ? <ReadinessControls endpoint={endpoint} version={version} saved={saved} readOnly={readOnly}
        admin={workspace.role === 'admin'} step={step} versions={versions} comparisonOnly={view === 'diff'}
        onApproval={() => { reload().catch((e) => setError(describeError(e))); }} /> :
        <Alert severity="info">Calculate and save a scenario in Steps 3–6 before validation or export.</Alert>) :
      !error && <p role="status">Loading scenario…</p>}
  </section>;
}
