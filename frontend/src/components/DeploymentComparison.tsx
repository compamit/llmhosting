import { useEffect, useState } from 'react';
import { Alert } from '@mui/material';
import { describeError, request } from '../api';
import { currency, formatNumber } from '../assessmentModel';

type Option = {
  id: string; title: string; blocker?: string; monthly_cost_range_usd?: [number, number] | null;
  annual_expected_usd?: number | null; gpus?: number; dependencies: string[];
  legs?: { model: string; fraction: number; mode: string; replicas: number; peak_rpm: number }[];
};
type Comparison = {
  options: Option[]; verdict: string; private_reference_hardware: boolean; engineering_cost: number;
  shared_components: { name: string; quantity: number; monthly_usd: number }[];
};

export function DeploymentComparison({ endpoint, revision }: { endpoint: string; revision: number }) {
  const [comparison, setComparison] = useState<Comparison>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    setComparison(undefined); setError('');
    request<Comparison>(`${endpoint}/deployment-comparison`, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setComparison(data); },
        (cause) => { if (!controller.signal.aborted) setError(describeError(cause)); });
    return () => controller.abort();
  }, [endpoint, revision]);
  return <section className="glass-panel panel-body assessment-panel">
    <h2>Compare deployment tracks</h2>
    {error && <Alert severity="error">{error}</Alert>}
    {!error && !comparison && <p role="status">Calculating deployment options…</p>}
    {comparison && <>
      <Alert severity="info">{comparison.verdict}</Alert>
      {comparison.private_reference_hardware && <p>Private capacity uses a reference H100 configuration. Validate model quality and measured throughput for the target deployment.</p>}
      <div className="decision-grid">{comparison.options.map((option) =>
        <article key={option.id} className="glass-panel panel-body">
          <h3>{option.title}</h3>
          {option.blocker && <Alert severity="warning">{option.blocker}</Alert>}
          {option.gpus !== undefined && <p>{formatNumber(option.gpus, 0)} GPUs · {currency(option.annual_expected_usd)} expected over 12 months</p>}
          {option.monthly_cost_range_usd && <p>{option.monthly_cost_range_usd.map((value) => currency(value)).join(' – ')} per month</p>}
          <ul>{option.legs?.map((leg) => <li key={leg.mode}>
            {Math.round(leg.fraction * 100)}% · {leg.model} · {leg.mode === 'managed_api'
              ? `${formatNumber(leg.peak_rpm, 0)} peak RPM` : `${formatNumber(leg.replicas, 0)} replicas`}
          </li>)}</ul>
          <p>{option.dependencies.join(' ')}</p>
        </article>)}</div>
      <section className="deployment-hub">
        <div><strong>AI governance hub</strong><p>Gateway · routing · safety controls · shared search and cache</p>
          <p>One-time engineering · {currency(comparison.engineering_cost)}</p>
          {comparison.shared_components.map((item) => <p key={item.name}>
            {item.name} · {currency(item.quantity * item.monthly_usd)}/month
          </p>)}</div>
        <ul aria-label="Deployment spokes">{comparison.options.map((option) => <li key={option.id}>{option.title}</li>)}</ul>
      </section>
    </>}
  </section>;
}
