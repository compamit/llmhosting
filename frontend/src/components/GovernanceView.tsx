import { useEffect, useState } from 'react';
import { Alert, Box, Paper, Typography } from '@mui/material';
import { describeError, request } from '../api';
import type { Workspace } from '../api';

type Entry = { id: string; username?: string; role?: string; model_id?: string; sku?: string;
  provider?: string; region?: string; source?: string; expires_at?: string };

export default function GovernanceView({ workspace, route }: { workspace: Workspace; route: string }) {
  const [data, setData] = useState<{ title: string; entries: Entry[] }[]>();
  const [error, setError] = useState('');
  const team = route === 'team';
  useEffect(() => {
    let active = true;
    const prefix = `/api/v1/workspaces/${workspace.id}`;
    const endpoints = team ? [['Workspace members', 'members']] :
      [['Benchmark evidence', 'benchmarks'], ['Price snapshots', 'price-snapshots']];
    setData(undefined); setError('');
    Promise.all(endpoints.map(async ([title, path]) => ({
      title, entries: await request<Entry[]>(`${prefix}/${path}`),
    }))).then((result) => { if (active) setData(result); },
      (e) => { if (active) setError(describeError(e)); });
    return () => { active = false; };
  }, [workspace.id, team]);
  return <Box sx={{ display: 'grid', gap: 2 }}><Typography component="h1" variant="h4">
    {team ? 'Team RBAC' : 'Benchmarks & Pricing'}</Typography>
    {error && <Alert severity="error">{error}</Alert>}
    {!data && !error && <p role="status">Loading workspace records…</p>}
    {data?.map(({ title, entries }) => <Paper key={title} variant="outlined" sx={{ p: 2 }}>
      <Typography component="h2" variant="h6">{title}</Typography>
      {entries.length ? <ul>{entries.map((item) => <li key={item.id}>
        {[item.username, item.role, item.model_id, item.provider, item.region, item.sku, item.source,
          item.expires_at && `Expires ${new Date(item.expires_at).toLocaleString()}`].filter(Boolean).join(' · ')}
      </li>)}</ul> : <p>No records in this workspace.</p>}
    </Paper>)}
  </Box>;
}
