import { lazy, Suspense, useEffect, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { Alert, Button, Checkbox, FormControlLabel, TextField } from '@mui/material';
import { ArrowRight, Box, Layers3, Plus } from 'lucide-react';
import { request } from '../../api';
import { currency, formatNumber, labels, startingInputs } from '../../assessmentModel';
import type { Assessment, DemandCase, Mode, PlanInputs, Result } from '../../assessmentModel';
import { ModelCatalogPicker } from '../ModelCatalogPicker';
import { FieldInfoPopover } from '../FieldInfoPopover';
import { VramThermometer } from '../VramThermometer';
import { EstateEditor, EstateSummary } from '../EstateWorkspace';
import { DemandTable, Numeric, Panel, Selection, type NumericOptions } from './AssessmentFields';

const Cluster3DView = lazy(() => import('../Cluster3DView'));

type Accelerator = { id: string; memory_gib: number; source_url: string };
type AcceleratorSku = Accelerator & { provider: string; gpus: number; vcpus: number; system_memory_gib: number };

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
  const renderNode = (node: typeof nodes[number], index: number) => <button type="button" key={`${node.name}-${index}`}
    aria-pressed={selected === index} className="topology-node" onClick={() => setSelected(index)}>
    <Box size={22} aria-hidden /><span>{node.name}</span>
  </button>;
  return <div>
    <div className="topology-actions" aria-label="Topology view">
      <Button aria-pressed={view === '2D'} onClick={() => setView('2D')}>2D Blueprint</Button>
      <Button startIcon={<Layers3 size={16} />} aria-pressed={view === 'Isometric'}
        onClick={() => setView('Isometric')}>Isometric topology</Button>
    </div>
    {view === 'Isometric' ? <Suspense fallback={<p role="status">Loading topology…</p>}>
      <Cluster3DView result={result} mode={mode} />
    </Suspense> : <>
    <div className="topology-hub-spoke" aria-label="Deployment blueprint">
      <div className="topology-entry">{nodes.slice(0, 2).map(renderNode)}</div>
      <div className="topology-spokes">
        {nodes.slice(2).map((node, index) => renderNode(node, index + 2))}
      </div>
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
      {inputs.mode !== 'managed_api' && peak && <VramThermometer infrastructure={peak.infrastructure} />}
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

export function AssessmentEditor({ step, draft, setDraft, saved, onSave, busy, readOnly, preferredTier }: {
  step: number; draft: PlanInputs; setDraft: (value: PlanInputs) => void; saved: Assessment | undefined;
  onSave: (event: FormEvent) => void; busy: boolean; readOnly: boolean; preferredTier?: string | null;
}) {
  const [caseIndex, setCaseIndex] = useState(1);
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [accelerators, setAccelerators] = useState<Accelerator[]>([]);
  const [skus, setSkus] = useState<AcceleratorSku[]>([]);
  useEffect(() => {
    if (step !== 6 || draft.mode === 'managed_api') return;
    const controller = new AbortController();
    void request<Accelerator[]>('/api/v1/catalog/accelerators', { signal: controller.signal })
      .then(setAccelerators, () => {});
    void request<AcceleratorSku[]>('/api/v1/catalog/accelerator-skus', { signal: controller.signal })
      .then(setSkus, () => {});
    return () => controller.abort();
  }, [step, draft.mode]);
  const typical = startingInputs(draft.task);
  const selected = draft.cases[caseIndex];
  const set = <K extends keyof PlanInputs>(key: K, value: PlanInputs[K]) => setDraft({ ...draft, [key]: value });
  const str = (key: 'task' | 'model_id' | 'runtime' | 'precision' | 'sku' | 'region' | 'provider', label: string) =>
    <div className="field-with-info">
      <TextField size="small" required label={label} value={draft[key]} onChange={(e) => set(key, e.target.value)} />
      <FieldInfoPopover fieldKey={key} label={label} />
    </div>;
  const num = (key: { [K in keyof PlanInputs]-?: PlanInputs[K] extends number ? K : never }[keyof PlanInputs],
    label: string, options?: NumericOptions) =>
    <Numeric label={label} value={draft[key]} infoKey={key} typical={typical[key]} onChange={(value) => set(key, value ?? 0)} {...options} />;
  type DemandKey = Exclude<keyof DemandCase, 'name'>;
  const caseNum = (key: DemandKey, label: string, options?: NumericOptions) =>
    <Numeric label={label} value={selected[key] ?? null} infoKey={key} typical={typical.cases[caseIndex][key] ?? undefined} {...options}
      onChange={(value) => set('cases', draft.cases.map((item, index) => index === caseIndex ?
        { ...item, [key]: key.startsWith('observed_') ? value : value ?? 0 } : item))} />;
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
            {caseNum('observed_work_units', 'Observed business units in the window', { min: .001 })}
            {caseNum('turns_per_work_unit', 'Turns per business unit', { min: .001 })}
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
          <details><summary>Prompt cache billing assumptions</summary><div className="assessment-form">
            {caseNum('prompt_cache_read_fraction', 'Share of input tokens read from cache', { max: 1 })}
            {caseNum('prompt_cache_write_fraction', 'Share of input tokens written to cache', { max: 1 })}
          </div></details>
          <details><summary>Derive service time from measured tokens</summary>
            <p>Use measured average times from the same workload. Estimated duration uses time to the first token plus time for the remaining tokens.</p>
            <div className="assessment-form">
              {caseNum('observed_ttft_ms', 'Measured mean time to first token (ms)', { min: .001 })}
              {caseNum('observed_tpot_ms', 'Measured mean time per following token (ms)', { min: .001 })}
            </div>
          </details>
        </Panel>}
        {step === 3 && <EstateEditor inputs={draft} onChange={(estate) => set('estate', estate)} />}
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
          <Button variant="outlined" onClick={() => setCatalogOpen(true)}>Browse model and hosting catalog</Button>
          <ModelCatalogPicker open={catalogOpen} mode={draft.mode} preferredTier={preferredTier}
            onClose={() => setCatalogOpen(false)} onSelect={(model) => {
              setDraft({ ...draft, model_id: model.model_id, provider: model.provider, sku: model.sku,
                region: model.region ?? draft.region, model_context: model.context_tokens,
                runtime: draft.mode === 'managed_api' ? 'Provider API' : 'vLLM candidate',
                precision: draft.mode === 'managed_api' ? 'Provider managed' : 'Confirm deployment precision',
                attention_layers: model.attention_layers, kv_heads: model.kv_heads, head_dimension: model.head_dimension,
                attention_type: model.attention_type, d_kv_latent: model.d_kv_latent, d_rope: model.d_rope,
                active_params_b: model.active_params_b,
                parameters_b: model.parameters_b ?? draft.parameters_b, availability_confirmed: false,
                data_policy_confirmed: false, input_usd_per_million: model.usd_input_per_million,
                output_usd_per_million: model.usd_output_per_million, gpu_usd_per_hour: null,
                cache_read_usd_per_million: model.usd_cache_read_per_million,
                cache_write_usd_per_million: model.usd_cache_write_per_million });
              setCatalogOpen(false);
            }} />
          <div className="assessment-form">
            <Selection label="Deployment mode" value={draft.mode} onChange={(value) => { set('mode', value as Mode); setCatalogOpen(true); }}>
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
                <Numeric label="Cache read USD per million tokens" value={draft.cache_read_usd_per_million ?? null} onChange={(v) => set('cache_read_usd_per_million', v)} />
                <Numeric label="Cache write USD per million tokens" value={draft.cache_write_usd_per_million ?? null} onChange={(v) => set('cache_write_usd_per_million', v)} />
              </> : <>
                <Selection label="Reference accelerator" value={accelerators.some((gpu) => gpu.id === draft.sku) ? draft.sku : ''}
                  onChange={(name) => {
                    const gpu = accelerators.find((item) => item.id === name);
                    if (gpu) setDraft({ ...draft, sku: gpu.id, gpu_memory_gib: gpu.memory_gib,
                      gpu_usd_per_hour: null, availability_confirmed: false,
                      gpu_bandwidth_gbps: null, gpu_prefill_tflops: null });
                  }}>
                  <option value="">Select an accelerator</option>
                  {accelerators.map((gpu) => <option key={gpu.id} value={gpu.id}>{gpu.id} · {gpu.memory_gib} GiB</option>)}
                </Selection>
                <Selection label="Reference cloud GPU instance" value={skus.some((sku) => sku.id === draft.sku) ? draft.sku : ''}
                  onChange={(name) => {
                    const sku = skus.find((item) => item.id === name);
                    if (sku) setDraft({ ...draft, sku: sku.id, provider: sku.provider, gpu_memory_gib: sku.memory_gib,
                      gpu_usd_per_hour: null, availability_confirmed: false, gpu_bandwidth_gbps: null, gpu_prefill_tflops: null });
                  }}>
                  <option value="">Select a provider instance</option>
                  {skus.map((sku) => <option key={sku.id} value={sku.id}>
                    {sku.provider} {sku.id} · {sku.gpus} GPU · {sku.vcpus} vCPU · {sku.system_memory_gib} GiB RAM
                  </option>)}
                </Selection>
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
          <Panel title="Comparison and sizing assumptions">
            <label className="comparison-slider">Private inference share for hybrid · {Math.round((draft.private_request_fraction ?? .8) * 100)}%
              <input type="range" min="5" max="95" step="5" value={(draft.private_request_fraction ?? .8) * 100}
                onChange={(event) => set('private_request_fraction', Number(event.target.value) / 100)} />
            </label>
            <details><summary>Show physics and formula</summary>
              <p>In-flight requests = arrival rate × mean service time. Active replicas use the larger of the
                throughput and slot requirements. Failover replicas are added after that calculation.</p>
              <p>Conventional attention stores keys and values. MLA stores compressed latent and positional values per layer.</p>
              <div className="assessment-form">
                <Numeric label="Concurrent sequence slots per replica" min={1} step={1}
                  value={draft.sequence_slots_per_replica ?? null} onChange={(v) => set('sequence_slots_per_replica', v)} />
                {draft.mode !== 'managed_api' && <>
                  <Selection label="Attention architecture" value={draft.attention_type ?? 'gqa'} onChange={(v) =>
                    setDraft({ ...draft, attention_type: v as PlanInputs['attention_type'], attention_layers: null,
                      kv_heads: null, head_dimension: null, d_kv_latent: null, d_rope: null })}>
                    <option value="mha">Multi-head (MHA)</option><option value="gqa">Grouped-query (GQA)</option>
                    <option value="mla">Multi-head latent (MLA)</option>
                  </Selection>
                  <Numeric label="Attention layers" min={1} step={1} value={draft.attention_layers ?? null} onChange={(v) => set('attention_layers', v)} />
                  {draft.attention_type === 'mla' ? <>
                    <Numeric label="KV latent dimension" min={1} step={1} value={draft.d_kv_latent ?? null} onChange={(v) => set('d_kv_latent', v)} />
                    <Numeric label="RoPE dimension" min={1} step={1} value={draft.d_rope ?? null} onChange={(v) => set('d_rope', v)} />
                  </> : <>
                    <Numeric label="Key/value heads" min={1} step={1} value={draft.kv_heads ?? null} onChange={(v) => set('kv_heads', v)} />
                    <Numeric label="KV head dimension" min={1} step={1} value={draft.head_dimension ?? null} onChange={(v) => set('head_dimension', v)} />
                  </>}
                  <Numeric label="Bytes per cache element" min={1} max={4} step={1} value={draft.kv_element_bytes ?? 2} onChange={(v) => set('kv_element_bytes', v ?? 2)} />
                  <Numeric label="Active model parameters (billions)" min={.001} value={draft.active_params_b ?? null} onChange={(v) => set('active_params_b', v)} />
                  <Numeric label="Bandwidth per GPU (GB/s)" min={.001} value={draft.gpu_bandwidth_gbps ?? null} onChange={(v) => set('gpu_bandwidth_gbps', v)} />
                  <Numeric label="Effective bandwidth fraction" min={.001} max={1} value={draft.bandwidth_efficiency ?? null} onChange={(v) => set('bandwidth_efficiency', v)} />
                  <Numeric label="Prefill TFLOP/s per GPU at selected precision" min={.001} value={draft.gpu_prefill_tflops ?? null} onChange={(v) => set('gpu_prefill_tflops', v)} />
                  <Numeric label="Effective compute fraction" min={.001} max={1} value={draft.compute_efficiency ?? null} onChange={(v) => set('compute_efficiency', v)} />
                </>}
                {draft.mode === 'managed_api' ?
                  <Numeric label="Private comparison GPU USD/hour" value={draft.gpu_usd_per_hour} onChange={(v) => set('gpu_usd_per_hour', v)} /> : <>
                    <Numeric label="Regional API comparison input USD per million tokens" value={draft.input_usd_per_million}
                      onChange={(v) => set('input_usd_per_million', v)} />
                    <Numeric label="Regional API comparison output USD per million tokens" value={draft.output_usd_per_million}
                      onChange={(v) => set('output_usd_per_million', v)} />
                  </>}
              </div>
            </details>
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
    {result?.estate && [3, 6].includes(step) && <EstateSummary result={result.estate} step={step} />}
  </>;
}
