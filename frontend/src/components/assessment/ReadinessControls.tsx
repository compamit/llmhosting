import { lazy, Suspense, useEffect, useState } from 'react';
import type { ChangeEvent, FormEvent } from 'react';
import { Alert, Button, Chip, TextField } from '@mui/material';
import { Download, ShieldCheck, UploadCloud } from 'lucide-react';
import { describeError, jsonPost, request, type Version } from '../../api';
import { currency, formatNumber, gateNames } from '../../assessmentModel';
import type { Assessment, Benchmark, Price, Readiness } from '../../assessmentModel';
import { CitationList } from '../LineageDetails';
import { EstateSummary } from '../EstateWorkspace';
import { DemandTable, Panel, Selection } from './AssessmentFields';

const ScenarioDiffView = lazy(() => import('../ScenarioDiffView'));

export function ReadinessControls({ endpoint, version, saved, readOnly, admin, step, versions, onApproval, comparisonOnly }: {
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
      if (file.size > 3 * 1024 * 1024) throw new Error('Benchmark JSON exceeds 3 MB');
      const payload = JSON.parse(await file.text());
      const path = payload?.runs ? 'benchmarks/vendor' : 'benchmarks';
      const item = await request<{ id: string }>(`${endpoint}/${path}`, jsonPost(payload));
      await reload(); setBenchmark(item.id);
    } catch (e) { setError(describeError(e)); } finally { setBusy(false); }
  }

  function downloadBenchmarkTemplate(vendor = false) {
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
          oom_errors: null, error_rate: null, output_tokens_per_second: null,
          goodput_calls_per_second: null, goodput_ttft_ms: null, goodput_tpot_ms: null,
        })),
    };
    const { measurements, ...deployment } = template;
    const bundle = { deployment, runs: measurements.map((run) => {
      const { observed_calls_per_second, p95_ttft_ms, p95_tpot_ms, ...measured_scope } = run;
      return { format: 'vllm', artifact: '', measured_scope };
    }) };
    const url = URL.createObjectURL(new Blob([JSON.stringify(vendor ? bundle : template, null, 2)], { type: 'application/json' }));
    const link = document.createElement('a'); link.href = url; link.download = vendor ? 'vendor-benchmark-bundle.json' : 'benchmark-template.json'; link.click();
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
        cache_read_usd_per_million: number('cache_read'), cache_write_usd_per_million: number('cache_write'),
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
        gpus_per_vm: Number(data.get('gpus')), pricing_term: data.get('term'),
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
  const componentsCost = result.components.reduce((total, component) => total + component.quantity * component.monthly_usd, 0);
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
      <Panel title="Rush-hour and server-crash tests">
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
          <Button startIcon={<Download size={16} />} onClick={() => downloadBenchmarkTemplate()}>Download measurement template</Button>
          <Button onClick={() => downloadBenchmarkTemplate(true)}>Download vendor bundle template</Button>
          <p>Use a vendor bundle to pair AIPerf JSON, GenAI-Perf JSON/CSV, or vLLM JSON with the measured test scope.</p>
        </div>
        <p>Review measured steady-state, burst, cold-start, and failover runs against the selected scenario and SLOs.</p>
        {readiness?.benchmark_grade && <Chip label={`Benchmark grade ${readiness.benchmark_grade}`} />}
        {plan.inputs.estate && <Alert severity="info">The current benchmark contract validates single deployments. Estate estimates remain preliminary.</Alert>}
        <DemandTable result={plan.result} />
      </Panel>
      <div className="stress-grid">
        {['steady', 'burst', 'cold_start', 'failover'].map((scenario) => {
          const metric = selectedBenchmark.find((item) => item.scenario === scenario);
          const names: Record<string, string> = { steady: 'Steady traffic', burst: 'Monday rush-hour test',
            cold_start: 'Cold start', failover: 'Server-crash test (N+1)' };
          const targetMeasured = readiness?.scenarios[scenario];
          const scorecard = readiness?.benchmark_scorecards?.[scenario];
          return <Panel key={scenario} title={names[scenario]}>
            {metric ? <>
              <Chip label={targetMeasured ? 'Meets targets' : 'Below target or incompatible'}
                color={targetMeasured ? 'success' : 'warning'} size="small" />
              <meter className={targetMeasured ? 'stress-pass' : 'stress-fail'} min={0} max={1}
                value={Math.min(1, metric.sustained_calls_per_second / Math.max(.001, plan.result.cases.at(-1)?.burst_calls_per_second ?? 1))}
                aria-label="Measured sustained throughput as a fraction of peak demand" />
              <div className="metric-row"><span>p95 TTFT</span><strong>{formatNumber(metric.p95_ttft_ms)} ms</strong></div>
              <div className="metric-row"><span>p95 TPOT</span><strong>{formatNumber(metric.p95_tpot_ms)} ms/token</strong></div>
              <div className="metric-row"><span>Sustained throughput</span><strong>{formatNumber(metric.sustained_calls_per_second, 3)} calls/s</strong></div>
              <div className="metric-row"><span>Replicas lost</span><strong>{metric.failed_replicas}</strong></div>
              {scorecard && <dl className="cost-breakdown">
                {Object.entries({ ttft: 'TTFT', tpot_or_itl: 'TPOT / ITL', output_throughput: 'Token throughput',
                  goodput: 'Goodput at SLO', errors: 'Error rate' }).map(([key, label]) => {
                  const check = scorecard.checks[key];
                  return <div className="benchmark-check" key={key}><dt>{label}</dt>
                    <dd>{check == null ? 'Insufficient evidence' : check ? 'Pass' : 'Fail'}</dd></div>;
                })}
              </dl>}
            </> : <p className="empty">No measurement for this scenario.</p>}
          </Panel>;
        })}
      </div>
    </> : <>
      {result.estate && <EstateSummary result={result.estate} step={8} />}
      <div className="kpi-grid">
        <Panel title="Expected monthly TCO"><strong>{currency(currentCost)}</strong></Panel>
        <Panel title="Cost per successful task"><strong>{currency(expected?.cost_per_successful_task, 6)}</strong></Panel>
        <Panel title="p95 burst TTFT"><strong>{formatNumber(selectedBenchmark.find((item) => item.scenario === 'burst')?.p95_ttft_ms)} ms</strong></Panel>
        <Panel title="Production readiness"><strong>{gatesPassed}/4 gates</strong></Panel>
      </div>
      <div className="assessment-columns">
        <Panel title="Final cost breakdown and scenario comparison">
          {scenarioPicker}
          <dl className="cost-breakdown">
            <dt>Model serving per month</dt><dd>{currency(currentCost == null ? null : currentCost - componentsCost)}</dd>
            <dt>Supporting services per month</dt><dd>{currency(componentsCost)}</dd>
            <dt>One-time setup</dt><dd>{currency(plan.inputs.one_time_usd)}</dd>
          </dl>
          {typeof currentCost === 'number' && currentCost > 0 && <div className="monthly-cost-bar"
            role="img" aria-label={`Expected monthly cost ${currency(currentCost)}, including ${currency(componentsCost)} in supporting services`}>
            <span style={{ width: `${Math.max(0, 1 - componentsCost / currentCost) * 100}%` }}>Model serving</span>
            {componentsCost > 0 && <span style={{ width: `${Math.min(1, componentsCost / currentCost) * 100}%` }}>Supporting services</span>}
          </div>}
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
        <Panel title="Four production checks and sign-off">
          {plan.inputs.estate && <Alert severity="info">Estate approval requires a benchmark contract for the combined workload.</Alert>}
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
              <TextField size="small" name="cache_read" label="Cache read USD per million tokens" type="number" inputProps={{ min: 0, step: 'any' }} />
              <TextField size="small" name="cache_write" label="Cache write USD per million tokens" type="number" inputProps={{ min: 0, step: 'any' }} />
            </> : <TextField size="small" required name="gpu" label="USD per GPU-hour" type="number" inputProps={{ min: 0, step: 'any' }} />}
            <Button type="submit" variant="outlined" disabled={busy}>Save price snapshot</Button>
          </form>}
          {addingPrice && !locked && plan.inputs.provider === 'Azure' && plan.inputs.mode !== 'managed_api' &&
            <form className="assessment-form component-row" onSubmit={fetchAzurePrice}>
              <TextField size="small" required name="meter" label="Azure Retail meter ID" />
              <TextField size="small" required name="gpus" label="GPUs per Azure VM" type="number"
                inputProps={{ min: 1, max: 16, step: 1 }} />
              <label className="assessment-select"><span>Azure pricing term</span><select name="term">
                <option value="on_demand">On demand</option><option value="one_year_reservation">One-year reservation</option>
              </select></label>
              <Button type="submit" variant="outlined" disabled={busy}>Fetch Azure retail price</Button>
            </form>}
          {readiness?.hosting_policy?.pending && <Alert severity="info">Hosting policy validation is waiting for evidence synthesis.</Alert>}
          {readiness?.hosting_policy?.violations.map((item) => <Alert key={item.message} severity="error">
            {item.message}<CitationList sources={item.sources} workspace={endpoint.split('/').at(-1)!} />
          </Alert>)}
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
