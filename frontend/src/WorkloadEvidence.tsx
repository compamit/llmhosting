import { useState } from 'react';
import { Alert, Button, Chip } from '@mui/material';
import { FileSearch, RefreshCw } from 'lucide-react';
import { artifactPath, describeError, request } from './api';
import type { DemandCase, PlanInputs } from './assessmentModel';
import { estateWorkloadFromPlan } from './components/EstateWorkspace';

type Source = {
  kind: 'brief' | 'artifact';
  file_name: string;
  locator: Record<string, unknown>;
  status: string;
  reference_id: string | null;
  artifact_id?: string;
  excerpt: string;
};
type Choice = { id: string; path: string; value: number; status: string; sources: Source[] };
type Field = { path: string; label: string; units: string; options: Choice[]; reason: string };
export type GraphRecommendation = {
  model_stack: string | null; hosting_track: string | null; service_scopes: string[];
  preferred_tier?: string | null;
  missing_metrics: string[]; source_review_limited: boolean;
  measured_work?: { label: string; unit: string; range_low: number; range_high: number;
    source_ref_ids: string[]; sources?: Source[] }[];
  ranges: Record<string, { range_low: number | null; range_high: number | null; basis: string;
    unit?: string; sources?: Source[] }>;
};
type Proposal = {
  fields: Field[]; capabilities: string[]; missing_expected: string[]; source_review_limited: boolean;
  graph_recommendation?: GraphRecommendation;
  observed_workloads?: { id: string; unit: string; low: number; high: number; window_basis: string;
    file_name: string; scope: string; workload?: string | null; fields: Field[] }[];
};
export type WorkloadEvidenceLink = {
  label: string; units: string; sources: Source[]; suggested_value: number; value: number;
  status: 'accepted' | 'overridden';
};

function SourceExcerpt({ source, workspaceId }: { source: Source; workspaceId: string }) {
  const location = Object.entries(source.locator).filter(([key]) => key !== 'bbox')
    .map(([key, value]) => `${key} ${String(value)}`).join(' · ');
  return <li className="workload-source">
    <div>
      {source.artifact_id ? <a href={`${artifactPath(workspaceId)}/${source.artifact_id}/content`}>{source.file_name}</a> :
        <strong>{source.file_name}</strong>}
      <span> · {location} · {source.status.replaceAll('_', ' ')}</span>
    </div>
    <blockquote>{source.excerpt}</blockquote>
  </li>;
}

export function WorkloadEvidence({ workspaceId, versionId, inputs, onApply, evidence, readOnly }: {
  workspaceId: string; versionId: string; inputs: PlanInputs;
  onApply: (draft: PlanInputs, selections: Record<string, string>) => void;
  evidence?: Record<string, WorkloadEvidenceLink>; readOnly: boolean;
}) {
  const [proposal, setProposal] = useState<Proposal>();
  const [chosen, choose] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const count = Object.values(chosen).filter(Boolean).length;
  const ranges = Object.entries(proposal?.graph_recommendation?.ranges ?? {});
  const hasCitedRange = ranges.some(([, range]) => (range.sources?.length ?? 0) > 0);

  async function generate() {
    setBusy(true); setError(''); setNotice('');
    try {
      setProposal(await request<Proposal>(`/api/v1/workspaces/${workspaceId}/versions/${versionId}/workload-proposal`));
      choose({});
    } catch (e) { setError(describeError(e)); } finally { setBusy(false); }
  }

  function apply() {
    if (!proposal || readOnly) return;
    const selected: Record<string, string> = {};
    const cases = inputs.cases.map((item) => ({ ...item }));
    for (const field of proposal.fields) {
      const choice = field.options.find((option) => option.id === chosen[field.path]);
      if (!choice) continue;
      const [scenario, attribute] = field.path.split('.');
      const demand = cases.find((item) => item.name === scenario);
      if (demand && attribute !== 'name' && Object.hasOwn(demand, attribute)) {
        demand[attribute as Exclude<keyof DemandCase, 'name'>] = choice.value;
        selected[field.path] = choice.id;
      }
    }
    onApply({ ...inputs, cases }, selected);
    setNotice(`${Object.keys(selected).length} values applied to the draft. Review the demand cases and calculate to save them.`);
  }

  function applyBusinessVolume(fields: Field[]) {
    const selected: Record<string, string> = {};
    const cases = inputs.cases.map((item) => ({ ...item }));
    for (const field of fields) {
      const choice = field.options[0];
      const [scenario, key] = field.path.split('.');
      const demand = cases.find((item) => item.name === scenario);
      if (demand && (key === 'observed_work_units' || key === 'interval_seconds')) {
        demand[key] = choice.value;
        selected[field.path] = choice.id;
      }
    }
    onApply({ ...inputs, cases }, selected);
    setNotice('Business volume and its source window were applied to all three demand cases. Review turns per unit, then calculate to save.');
  }

  function addEstateVolume(bundle: NonNullable<Proposal['observed_workloads']>[number]) {
    const estate = inputs.estate;
    if (!estate || readOnly || estate.workloads.length >= 30) return;
    const base = (bundle.workload || bundle.scope || `${bundle.unit} workload`).slice(0, 90);
    let name = base;
    let suffix = 2;
    while (estate.workloads.some((item) => item.name === name)) name = `${base} ${suffix++}`;
    const workload = estateWorkloadFromPlan(inputs, name, estate.pools[0].name);
    for (const field of bundle.fields) {
      const [scenario, key] = field.path.split('.');
      const demand = workload.cases.find((item) => item.name === scenario);
      if (demand && (key === 'observed_work_units' || key === 'interval_seconds')) demand[key] = field.options[0].value;
    }
    onApply({ ...inputs, estate: { ...estate, workloads: [...estate.workloads, { ...workload,
      driver_type: 'fixed_estate', observed_bundle_id: bundle.id, citation: bundle.file_name }] } }, {});
    setNotice('Added the fixed workload and its source window to the estate. Calculate to save the citation links.');
  }

  return <section className="glass-panel panel-body assessment-panel">
    <div className="workload-proposal-heading">
      <div><h2>Evidence-backed workload proposal</h2>
        <p>Review workload inputs and business volume ranges from the solution brief and uploaded evidence.</p></div>
      <Button startIcon={proposal ? <RefreshCw size={16} /> : <FileSearch size={16} />}
        variant="outlined" disabled={busy} onClick={generate}>
        {busy ? 'Reading evidence…' : proposal ? 'Refresh proposals' : 'Propose from evidence'}
      </Button>
    </div>
    {error && <Alert severity="error">{error}</Alert>}
    {notice && <Alert severity="success">{notice}</Alert>}
    {proposal && <>
      {!!proposal.observed_workloads?.length && <section>
        <h3>Size directly from business volume</h3>
        {proposal.observed_workloads.map((bundle) => <div key={bundle.id} className="metric-row">
          <span>{bundle.low.toLocaleString()}–{bundle.high.toLocaleString()} {bundle.unit}
            {bundle.workload && ` · ${bundle.workload}`} · {bundle.file_name}
            {bundle.scope && ` · ${bundle.scope}`} · {bundle.window_basis} per observation</span>
          {!readOnly && <Button onClick={() => applyBusinessVolume(bundle.fields)}>Use this volume</Button>}
          {!readOnly && inputs.estate && <Button onClick={() => addEstateVolume(bundle)}
            disabled={inputs.estate.workloads.length >= 30
              || inputs.estate.workloads.some((item) => item.observed_bundle_id === bundle.id)}>Add cited volume to estate</Button>}
        </div>)}
      </section>}
      {proposal.capabilities.length > 0 && <div className="workload-capabilities" aria-label="Capabilities suggested from solution brief">
        {proposal.capabilities.map((item) => <Chip size="small" key={item} label={item} />)}</div>}
      {proposal.missing_expected.length > 0 && <Alert severity="info">Expected values still need input or evidence: {proposal.missing_expected.join(', ')}.</Alert>}
      {proposal.source_review_limited && <Alert severity="info">The scan used the first 500 matching references, with reviewed references first.</Alert>}
      {proposal.graph_recommendation && <details open>
        <summary>Knowledge graph recommendations</summary>
        <GraphRecommendationSummary suggested={proposal.graph_recommendation} workspaceId={workspaceId} />
        {ranges.length > 0 && <div className="table-scroll"><table>
          <thead><tr><th>Demand input</th><th>Range</th><th>Basis and sources</th></tr></thead>
          <tbody>{ranges.map(([path, range]) => <tr key={path}>
            <td>{path.replaceAll(/[_\.]/g, ' ')}</td>
            <td>{range.range_low === null || range.range_high === null ? 'Needs evidence' :
              `${range.range_low.toLocaleString(undefined, { maximumFractionDigits: 5 })}–${range.range_high.toLocaleString(undefined,
                { maximumFractionDigits: 5 })}${range.unit ? ` ${range.unit}` : ''}`}</td>
            <td>{range.basis}{!!range.sources?.length && <details><summary>View range sources</summary>
              <ul>{range.sources.map((source) => <SourceExcerpt key={source.reference_id} source={source} workspaceId={workspaceId} />)}</ul>
            </details>}</td>
          </tr>)}</tbody></table></div>}
      </details>}
      {proposal.fields.length === 0 && !hasCitedRange && <p className="empty">No supported workload metrics were found in these sources.</p>}
      <div className="workload-proposals">
        {proposal.fields.map((field) => <fieldset className="workload-field" key={field.path}>
          <legend>{field.label} · {field.path.split('.')[0]}</legend>
          <p>{field.reason}</p>
          {field.options.map((option, index) => <div className="workload-choice" key={option.id}>
            <input type="radio" name={field.path} id={option.id} checked={chosen[field.path] === option.id}
              disabled={readOnly} onChange={() => choose((previous) => ({ ...previous, [field.path]: option.id }))} />
            <div><label htmlFor={option.id}><strong>{option.value} {field.units}</strong> · {option.status.replaceAll('_', ' ')}</label>
              <details><summary>View source {index + 1}</summary>
                <ul>{option.sources.map((source, i) => <SourceExcerpt key={`${source.reference_id ?? 'brief'}-${i}`}
                  source={source} workspaceId={workspaceId} />)}</ul>
              </details>
            </div>
          </div>)}
          {!readOnly && chosen[field.path] && <Button size="small" onClick={() =>
            choose((previous) => ({ ...previous, [field.path]: '' }))}>Clear choice</Button>}
        </fieldset>)}
      </div>
      {!readOnly && proposal.fields.length > 0 &&
        <Button variant="contained" disabled={!count || busy} onClick={apply}>Apply selected values ({count})</Button>}
    </>}
    {evidence && Object.keys(evidence).length > 0 && <details className="saved-workload-evidence">
      <summary>Saved workload citations ({Object.keys(evidence).length})</summary>
      <ul>{Object.entries(evidence).map(([path, value]) => <li key={path}>
        <strong>{value.label}</strong> · {path.split('.')[0]} · {value.value} {value.units} · {value.status}
        <ul>{value.sources.map((source, i) => <SourceExcerpt key={`${source.reference_id ?? 'brief'}-${i}`}
          source={source} workspaceId={workspaceId} />)}</ul>
      </li>)}</ul>
    </details>}
  </section>;
}

export function GraphRecommendationSummary({ suggested, workspaceId }: { suggested: GraphRecommendation; workspaceId?: string }) {
  return <>
    {suggested.service_scopes.length > 0 && <p>Service scopes · {suggested.service_scopes.map((value) => value.replaceAll('_', ' ')).join(', ')}</p>}
    {suggested.model_stack && <p>{suggested.model_stack}</p>}
    {suggested.hosting_track === 'self_hosted' && <p>Documented placement policy indicates self-managed hosting. Confirm eligibility in Step 5.</p>}
    {!!suggested.measured_work?.length && <div>
      <h3>Reported business volumes</h3>
      <p>Use a volume as observed business units when it represents this workflow. Confirm the observation window and turns per unit.</p>
      <ul>{suggested.measured_work.map((item) =>
        <li key={`${item.unit}-${item.range_low}-${item.range_high}`}>
          {item.range_low.toLocaleString()}{item.range_low !== item.range_high && `–${item.range_high.toLocaleString()}`} {item.unit}
          {workspaceId && !!item.sources?.length && <ul>{item.sources.map((source) =>
            <SourceExcerpt key={source.reference_id} source={source} workspaceId={workspaceId} />)}</ul>}
        </li>)}</ul>
    </div>}
    {suggested.source_review_limited && <p>The knowledge graph reached its concept limit. Original citations are available in the audit view.</p>}
  </>;
}
