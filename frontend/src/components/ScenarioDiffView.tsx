import { Box, Paper, Typography } from '@mui/material';
import { DataGrid } from '@mui/x-data-grid';
import type { GridColDef } from '@mui/x-data-grid';
import { CartesianGrid, Legend, Line, LineChart, ReferenceDot, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { currency, formatNumber, labels } from '../assessmentModel';
import type { PlanInputs, Result } from '../assessmentModel';

export default function ScenarioDiffView({ result, other, label, otherLabel, burst, otherBurst, gatesPassed, otherGatesPassed,
  inputs, otherInputs }: {
  result: Result; other?: Result; label: string; otherLabel?: string; burst?: number; otherBurst?: number;
  gatesPassed: number; otherGatesPassed?: number; inputs: PlanInputs; otherInputs?: PlanInputs;
}) {
  const current = result.cases.find((item) => item.name === 'expected');
  const baseline = other?.cases.find((item) => item.name === 'expected');
  const columns: GridColDef[] = [
    { field: 'metric', headerName: 'Metric', flex: 1, minWidth: 155 },
    { field: 'current', headerName: label, minWidth: 125, flex: 1 },
    { field: 'baseline', headerName: otherLabel ?? 'Comparison', minWidth: 125, flex: 1 },
    { field: 'delta', headerName: 'Delta', minWidth: 100 },
  ];
  const number = (value: number | null | undefined) => formatNumber(value ?? undefined);
  type MetricValue = number | null | undefined;
  const metrics: [string, MetricValue, MetricValue, (value: MetricValue) => string][] = [
    ['Monthly TCO', current?.monthly_usd, baseline?.monthly_usd, currency],
    ['Cost per successful task', current?.cost_per_successful_task, baseline?.cost_per_successful_task,
      (value?: number | null) => currency(value, 6)],
    ['p95 burst TTFT (ms)', burst, otherBurst, number],
    ['Production readiness', gatesPassed, otherGatesPassed, (value) => value == null ? '—' : `${value}/4 gates`],
    ['Total GPUs', result.sizing.total_gpus, other?.sizing.total_gpus, number],
    ['Planned replicas / units', result.sizing.planned_replicas, other?.sizing.planned_replicas, number],
    ['Expected burst calls/s', current?.burst_calls_per_second, baseline?.burst_calls_per_second, number],
    ['Three-year TCO', current?.cumulative_usd?.at(-1), baseline?.cumulative_usd?.at(-1), currency],
  ];
  const rows = metrics.map(([metric, currentValue, baselineValue, format], id) => {
    return { id, metric, current: format(currentValue), baseline: format(baselineValue),
      delta: typeof currentValue === 'number' && typeof baselineValue === 'number' ?
        (metric === 'Production readiness' ? `${currentValue - baselineValue} gates` : format(currentValue - baselineValue)) : '—' };
  });
  [
    ['Deployment mode', labels[inputs.mode], otherInputs && labels[otherInputs.mode]],
    ['Model', inputs.model_id, otherInputs?.model_id],
    ['Serving runtime', inputs.runtime, otherInputs?.runtime],
    ['SKU', inputs.sku, otherInputs?.sku],
    ['Region', inputs.region, otherInputs?.region],
    ['Price basis', result.price_basis, other?.price_basis],
  ].forEach(([metric, current, reference]) => rows.push({
    id: rows.length, metric: metric ?? '', current: current ?? '—', baseline: reference ?? '—',
    delta: reference === undefined ? '—' : current === reference ? 'Same' : 'Changed',
  }));
  const points = (current?.cumulative_usd ?? []).slice(0, 12).map((value, i) =>
    ({ month: i + 1, current: value, baseline: baseline?.cumulative_usd?.[i] }));
  const crossing = points.find((item, i) => {
    const previous = points[i - 1];
    if (previous?.baseline === undefined || item.baseline === undefined) return false;
    const previousDelta = previous.current - previous.baseline;
    const delta = item.current - item.baseline;
    return previousDelta !== 0 && (delta === 0 || Math.sign(previousDelta) !== Math.sign(delta));
  });
  return <Box sx={{ display: 'grid', gap: 2, minWidth: 0 }}>
    <Box className="kpi-grid">{rows.slice(0, 4).map((item) => <Paper variant="outlined" key={item.id} sx={{ p: 2 }}>
      <Typography color="text.secondary" variant="body2">{item.metric}</Typography>
      <Typography component="strong" variant="h6">{item.current}</Typography>
      <Typography variant="caption" display="block">Delta {item.delta}</Typography>
    </Paper>)}</Box>
    <Paper variant="outlined" sx={{ p: 2, minWidth: 0 }}>
      <Typography component="h2" variant="subtitle1">12-month cumulative cost</Typography>
      {points.length ? <>
        <Box sx={{ width: '100%', height: 270 }} role="img" aria-label="12-month cumulative cost chart">
          <ResponsiveContainer><LineChart data={points}>
            <CartesianGrid stroke="#334155" strokeDasharray="4 4" />
            <XAxis dataKey="month" stroke="#94a3b8" /><YAxis stroke="#94a3b8" width={62}
              tickFormatter={(value) => value >= 1000 ? `$${Number((value / 1000).toFixed(1))}k` : currency(value)} />
            <Tooltip formatter={(value) => currency(Number(value))}
              contentStyle={{ background: '#0f172a', borderColor: '#334155' }} /><Legend />
            <Line dataKey="current" name={label} stroke="#67e8f9" strokeWidth={2} dot={false} />
            {baseline?.cumulative_usd && <Line dataKey="baseline" name={otherLabel} stroke="#a78bfa" strokeWidth={2} dot={false} />}
            {crossing && <ReferenceDot x={crossing.month} y={crossing.current} r={5} fill="#fbbf24" />}
          </LineChart></ResponsiveContainer>
        </Box>
        {baseline?.cumulative_usd && <Typography variant="body2">{crossing ?
          `Cost crossover occurs by month ${crossing.month}.` : 'No cost crossover in the displayed period.'}</Typography>}
      </> : <Typography variant="body2" color="text.secondary">Save a scenario with pricing to display cumulative cost.</Typography>}
    </Paper>
    <Box sx={{ height: 450, minWidth: 0 }}><DataGrid aria-label="Scenario comparison matrix" rows={rows}
      columns={columns} hideFooter disableRowSelectionOnClick
      sx={{ bgcolor: 'var(--data-surface)', '& .MuiDataGrid-columnHeaders': { color: 'var(--accent)' } }} /></Box>
  </Box>;
}
