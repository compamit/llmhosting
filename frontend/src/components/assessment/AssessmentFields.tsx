import type { ReactNode } from 'react';
import { TextField } from '@mui/material';
import { formatNumber, type Result } from '../../assessmentModel';
import { FieldInfoPopover } from '../FieldInfoPopover';

export type NumericOptions = { min?: number; max?: number; step?: number | string };

export function Numeric({ label, value, onChange, min = 0, max, step = 'any', infoKey = label, typical }: NumericOptions & {
  label: string; value: number | null; onChange: (value: number | null) => void;
  infoKey?: string; typical?: number;
}) {
  return <div className="field-with-info"><TextField size="small" type="number" label={label} value={value ?? ''}
    onChange={(event) => onChange(event.target.value === '' ? null : Number(event.target.value))}
    slotProps={{ htmlInput: { min, max, step } }} />
    <FieldInfoPopover fieldKey={infoKey} label={label} onApplyDefault={typical === undefined ? undefined : () => onChange(typical)} />
  </div>;
}

export function Selection({ label, value, onChange, children }: {
  label: string; value: string; onChange: (value: string) => void; children: ReactNode;
}) {
  return <div className="field-with-info"><label className="assessment-select"><span>{label}</span>
    <select aria-label={label} value={value} onChange={(event) => onChange(event.target.value)}>{children}</select>
  </label><FieldInfoPopover fieldKey={label} label={label} /></div>;
}

export function Panel({ title, children }: { title: string; children: ReactNode }) {
  return <section className="glass-panel panel-body assessment-panel"><h2>{title}</h2>{children}</section>;
}

export function DemandTable({ result }: { result: Result }) {
  return <div className="table-scroll"><table><thead><tr>
    <th>Scenario</th><th>Burst calls/s</th><th>In flight</th><th>Context tokens</th><th>RPM</th><th>TPM</th>
  </tr></thead><tbody>{result.cases.map((item) => <tr key={item.name}>
    <th scope="row">{item.name}</th><td>{formatNumber(item.burst_calls_per_second, 3)}</td>
    <td>{formatNumber(item.burst_in_flight, 0)}</td><td>{formatNumber(item.context_tokens, 0)}</td>
    <td>{formatNumber(item.requests_per_minute, 0)}</td><td>{formatNumber(item.tokens_per_minute, 0)}</td>
  </tr>)}</tbody></table></div>;
}
