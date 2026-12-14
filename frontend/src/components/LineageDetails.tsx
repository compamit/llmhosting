import { artifactPath } from '../api';
import { currency, formatNumber } from '../assessmentModel';
import { EstateSummary, type EstateResult } from './EstateWorkspace';

export type Citation = { file_name: string; locator: Record<string, unknown>; excerpt?: string; artifact_id?: string };
export type HostingPolicy = { pending: boolean; violations: { message: string; sources: Citation[] }[]; sources: Citation[] };
type Values = Record<string, string | number>;
export type Lineage = {
  revision: number; stale: boolean; policy: HostingPolicy;
  estate?: { outputs: EstateResult };
  links: { source: string; target: string; label: string }[];
  cases: {name: string; inputs: Values; outputs: Values; evidence: {
    field: string; label: string; status: string; workload?: string; basis?: string; sources: Citation[];
  }[]}[];
  sizing: { depends_on: string[]; inputs: Values; outputs: Values; peak_replica?: Record<string, string | number | boolean | null> };
  cost: { depends_on: string[]; formula: string; inputs: Values; price_basis: string;
    components: {name: string; quantity: number; monthly_usd: number}[]; price?: { id: string; source: string };
    catalog_reference?: { price_source: string; observed_on: string } };
};

const fieldNames: Record<string, string> = { observed_work_units: 'Observed business volume',
  interval_seconds: 'Observation window (seconds)', burst_in_flight: 'Peak requests in flight',
  monthly_usd: 'Monthly total', context_tokens: 'Context tokens', total_gpus: 'Total GPUs' };
const label = (key: string) => fieldNames[key] ?? key.replaceAll('_', ' ');

function ValuesList({ values }: { values: Values }) {
  return <dl className="cost-breakdown">{Object.entries(values).map(([key, value]) =>
    <div key={key}><dt>{label(key)}</dt><dd>{typeof value === 'number' ?
      key === 'monthly_usd' ? currency(value) : formatNumber(value, 5) : value}</dd></div>)}</dl>;
}

export function CitationList({ sources, workspace }: { sources: Citation[]; workspace: string }) {
  return <ul>{sources.map((source, i) => <li key={i}>
    {source.artifact_id ? <a href={`${artifactPath(workspace)}/${source.artifact_id}/content`}>{source.file_name}</a> : source.file_name}
    {' · '}{Object.entries(source.locator).filter(([key]) => !['bbox', 'image_box'].includes(key))
      .map(([key, value]) => `${key} ${String(value)}`).join(', ')}
    {source.excerpt && <p>{source.excerpt}</p>}
  </li>)}</ul>;
}

export default function LineageDetails({ trail, step, workspace }: { trail: Lineage; step: number; workspace: string }) {
  if (![2, 3, 4, 6, 8].includes(step)) return null;
  return <section aria-label="Saved calculation lineage">
    <p>Scenario revision {trail.revision}{trail.stale && ' · evidence changed since calculation'}</p>
    {step === 4 ? <>
      {trail.policy.pending && <p>Evidence synthesis is pending.</p>}
      {trail.policy.violations.map((item) => <p key={item.message}>{item.message}</p>)}
      {trail.policy.sources.length ? <CitationList sources={trail.policy.sources} workspace={workspace} /> :
        <p>No enforceable hosting rule was extracted for the saved scenario.</p>}
    </> : <>
      {step === 6 && <>
        <h3>Serving configuration and capacity</h3>
        <p>Depends on {trail.sizing.depends_on.join(' and ')}.</p>
        <ValuesList values={trail.sizing.inputs} /><ValuesList values={trail.sizing.outputs} />
        {trail.sizing.peak_replica && <ValuesList values={Object.fromEntries(Object.entries(trail.sizing.peak_replica)
          .filter((entry): entry is [string, string | number] => typeof entry[1] === 'number' || typeof entry[1] === 'string'))} />}
      </>}
      {step === 8 && <>
        <h3>Monthly cost calculation</h3>
        <p>{trail.cost.formula}. Depends on {trail.cost.depends_on.join(' and ')}.</p>
        <p>Price basis · {trail.cost.price_basis}</p>
        {trail.cost.price && <p>Snapshot {trail.cost.price.id} · {trail.cost.price.source}</p>}
        {trail.cost.catalog_reference && <p>Planning rates match the catalog entry observed {trail.cost.catalog_reference.observed_on}.
          {' '}<a href={trail.cost.catalog_reference.price_source} target="_blank" rel="noreferrer">Catalog price source</a></p>}
        <ValuesList values={trail.cost.inputs} />
        {trail.cost.components.map((item, i) =>
          <p key={i}>{item.name} · {currency(item.quantity * item.monthly_usd)} per month</p>)}
        <ValuesList values={Object.fromEntries(trail.cases
          .filter((item) => item.outputs.monthly_usd !== undefined)
          .map((item) => [`${item.name} monthly cost`, currency(Number(item.outputs.monthly_usd))]))} />
      </>}
      <h3>Demand inputs and sources</h3>
      {trail.cases.map((item) => <details key={item.name} open={item.name === (step === 6 ? 'peak' : 'expected')}>
        <summary>{item.name[0].toUpperCase() + item.name.slice(1)} demand case</summary>
        <ValuesList values={item.inputs} /><ValuesList values={item.outputs} />
        {item.evidence.length ? item.evidence.map((entry) => <div key={entry.field}>
          <strong>{entry.label} · {entry.status}</strong>
          {entry.workload && <p>Workload · {entry.workload}</p>}
          {entry.basis && <p>Basis · {entry.basis}</p>}
          <CitationList sources={entry.sources} workspace={workspace} />
        </div>) : <p>This case uses scenario inputs without attached citations.</p>}
      </details>)}
      {trail.estate && [3, 6, 8].includes(step) && <EstateSummary result={trail.estate.outputs} step={step} />}
    </>}
  </section>;
}
