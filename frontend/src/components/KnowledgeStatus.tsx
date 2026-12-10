import { useEffect, useState } from 'react';
import { Alert, Button, Chip } from '@mui/material';
import { describeError, request } from '../api';

type Status = {
  evidence_revision: number;
  graph_sync_revision: number;
  knowledge: { concept_count: number } | null;
  status: string | null;
  graph_backend: 'neo4j' | 'postgres';
  graph_healthy: boolean;
  profile: Record<string, { value: string; source_ref_ids: string[] }[]> | null;
};

export function KnowledgeStatus({ workspaceId, versionId, readOnly }: {
  workspaceId: string; versionId: string; readOnly: boolean;
}) {
  const [record, setRecord] = useState<Status>();
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const endpoint = `/api/v1/workspaces/${workspaceId}/versions/${versionId}`;
  useEffect(() => {
    const controller = new AbortController();
    const check = () => {
      void request<Status>(`${endpoint}/knowledge`, { signal: controller.signal }).then((status) => {
        if (!controller.signal.aborted) setRecord(status);
      }, (cause) => { if (!controller.signal.aborted) setError(describeError(cause)); });
    };
    check();
    const timer = window.setInterval(check, 5000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [endpoint]);
  async function refresh() {
    setPending(true); setError('');
    try {
      await request(`${endpoint}/knowledge-refresh`, { method: 'POST' });
      setRecord(await request<Status>(`${endpoint}/knowledge`));
    } catch (e) { setError(describeError(e)); } finally { setPending(false); }
  }
  if (!record && !error) return null;
  const active = ['queued', 'running', 'retrying'].includes(record?.status ?? '');
  return <section className="glass-panel panel-body brief" aria-label="Enterprise knowledge">
    <div className="topology-actions" style={{ alignItems: 'center', gap: 8, marginBottom: 0 }}>
      <strong>Enterprise knowledge</strong>
      {record && <Chip size="small" variant="outlined" color={record.graph_healthy ? 'info' : 'warning'}
        label={record.graph_backend === 'postgres' ? 'PostgreSQL graph' :
          record.graph_healthy ? 'Neo4j connected' : 'Neo4j unavailable'} />}
      <span role="status">{record?.status === 'failed' ? 'Processing failed' : active ? 'Processing evidence…' :
        record?.knowledge ? `${record.knowledge.concept_count} concepts` : 'No bundle available'}</span>
      {record?.knowledge && <Button component="a" href={`${endpoint}/okf-bundle`}>Download OKF bundle</Button>}
      {!readOnly && <Button disabled={pending || active} onClick={refresh}>Rebuild knowledge</Button>}
    </div>
    {error && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
    {!!Object.keys(record?.profile ?? {}).length && <details><summary>Enterprise profile</summary>
      <dl>{Object.entries(record?.profile ?? {}).map(([field, entries]) => <div key={field}>
        <dt>{field.replaceAll('_', ' ')}</dt><dd>{entries.map((entry) => entry.value).join(', ')}</dd>
      </div>)}</dl>
    </details>}
  </section>;
}
