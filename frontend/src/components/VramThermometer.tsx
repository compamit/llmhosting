import { Thermometer } from 'lucide-react';
import { formatNumber, type CaseResult } from '../assessmentModel';

export function VramThermometer({ infrastructure }: { infrastructure: CaseResult['infrastructure'] }) {
  const segments = [
    { label: 'Model weights', color: 'var(--vram-weights)', value: infrastructure.weights_gib ?? 0 },
    { label: 'KV cache', color: 'var(--vram-cache)', value: infrastructure.kv_cache_gib ?? 0 },
    { label: 'Runtime', color: 'var(--vram-runtime)', value: infrastructure.runtime_gib ?? 0 },
  ];
  const used = segments.reduce((sum, segment) => sum + segment.value, 0);
  const capacity = infrastructure.usable_vram_gib ?? 0;
  if (!capacity) return null;
  return <section className="vram-gauge" aria-label="Peak GPU memory per replica">
    <header><Thermometer size={23} aria-hidden /><div><h3>Peak memory per replica</h3>
      <strong>{formatNumber(used)} / {formatNumber(capacity)} GiB usable</strong></div></header>
    <div className="vram-gauge-track" role="meter" aria-label="Peak VRAM usage in GiB" aria-valuemin={0}
      aria-valuemax={capacity} aria-valuenow={Math.min(used, capacity)}>
      {segments.map(({ label, color, value }) => <span key={label} style={{ background: color, flexBasis: `${value / capacity * 100}%` }} />)}
    </div>
    <ul>{segments.map(({ label, color, value }) => <li key={label}>
      <i style={{ background: color }} aria-hidden />{label} <strong>{formatNumber(value)} GiB</strong>
    </li>)}</ul>
    {infrastructure.memory_sequence_slots != null && <p>Memory fits {formatNumber(infrastructure.memory_sequence_slots, 0)} simultaneous sequences at peak context.</p>}
    {infrastructure.prefill_compute_ms != null && <p className={infrastructure.compute_bottleneck ? 'vram-warning' : undefined}>
      Estimated compute-only prefill {formatNumber(infrastructure.prefill_compute_ms)} ms{infrastructure.compute_bottleneck && ' · Exceeds TTFT objective'}
    </p>}
    {infrastructure.decode_weight_bandwidth_tps != null && <p>Weight-bandwidth decode estimate {formatNumber(infrastructure.decode_weight_bandwidth_tps)} tokens/s.</p>}
  </section>;
}
