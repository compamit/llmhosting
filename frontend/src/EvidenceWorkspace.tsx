import { useCallback, useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Alert, Button, TextField } from '@mui/material';
import { ArrowRight, UploadCloud } from 'lucide-react';
import { artifactPath, describeError, gql, jsonPost, request, versionFields } from './api';
import EvidenceInspectorView from './components/EvidenceInspectorView';
import { Pager, Status } from './components/EvidenceDisplay';
import type { Artifact, Version, Workspace } from './api';

interface Props {
  workspace: Workspace;
  version: Version;
  update: (version: Version) => void;
  routeStep: string;
  goToReview: () => void;
  openStep: (step: string) => void;
  readOnly: boolean;
}

export function EvidenceWorkspace({ workspace, version, update, routeStep, goToReview, openStep, readOnly }: Props) {
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [publicWebsite, setPublicWebsite] = useState('');
  const [jobProgress, setJobProgress] = useState<Record<string, number>>({});
  const field = version.dagState.step1?.desired_solution;
  const [solution, setSolution] = useState(typeof field?.value === 'string' ? field.value : workspace.desiredSolution);
  const fileInput = useRef<HTMLInputElement>(null);
  const streams = useRef(new Map<string, EventSource>());
  const endpoint = artifactPath(workspace.id);
  const versionResource = `/api/v1/workspaces/${workspace.id}/versions/${version.id}`;
  const refresh = useCallback(async () => {
    try { setArtifacts(await request<Artifact[]>(`${endpoint}?offset=${offset}&version_id=${version.id}`)); }
    catch (e) { setError(describeError(e)); }
  }, [endpoint, offset, version.id]);
  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    const active = streams.current;
    return () => { for (const stream of active.values()) stream.close(); active.clear(); };
  }, [refresh]);
  useEffect(() => {
    const processing = artifacts.filter((artifact) => artifact.job_id &&
      ['running', 'retrying', 'queued'].includes(artifact.processing_status));
    const wanted = new Set(processing.map((artifact) => artifact.job_id!));
    for (const [id, stream] of streams.current) {
      if (!wanted.has(id)) { stream.close(); streams.current.delete(id); }
    }
    for (const artifact of processing) {
      const id = artifact.job_id!;
      if (streams.current.has(id)) continue;
      const stream = new EventSource(`/api/v1/jobs/${id}/events`);
      streams.current.set(id, stream);
      stream.addEventListener('progress', (event: MessageEvent) => {
        const data = JSON.parse(event.data) as { status: string; progress?: number };
        if (typeof data.progress === 'number') setJobProgress((last) => ({ ...last, [id]: data.progress! }));
        setArtifacts((last) => last.map((item) => item.job_id === id
          ? { ...item, processing_status: data.status } : item));
      });
      function terminal(event: Event) {
        if (event.type === 'error' && !(event instanceof MessageEvent)) return;
        stream.close(); streams.current.delete(id); void refresh();
      }
      stream.addEventListener('completed', terminal);
      stream.addEventListener('error', terminal);
    }
    if (!processing.length) return;
    const poll = window.setInterval(refresh, 6_000);
    return () => clearInterval(poll);
  }, [artifacts, refresh]);

  async function upload(files: FileList | null) {
    if (!files?.length || readOnly || busy) return;
    setBusy(true); setError('');
    const errors = [];
    try {
      for (const file of Array.from(files)) {
        const form = new FormData(); form.append('file', file);
        try { await request(`${endpoint}?version_id=${version.id}`, { method: 'POST', body: form }); }
        catch (e) { errors.push(`${file.name}: ${describeError(e)}`); }
      }
      if (offset !== 0) setOffset(0);
      else await refresh();
      if (errors.length) setError(errors.join(' · '));
    } finally { setBusy(false); }
  }

  async function addWebsite() {
    setBusy(true); setError('');
    try {
      await request(`${versionResource}/public-evidence`, jsonPost({ url: publicWebsite.trim() }));
      setPublicWebsite('');
      if (offset !== 0) setOffset(0); else await refresh();
    } catch (e) { setError(describeError(e)); } finally { setBusy(false); }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (readOnly) { goToReview(); return; }
    setBusy(true); setError('');
    try {
      const data = await gql<{ saveSolutionIntake: Version }>(
        `mutation($w:UUID!, $v:UUID!, $s:String!, $r:Int!) {
           saveSolutionIntake(workspaceId:$w, versionId:$v, desiredSolution:$s, expectedRevision:$r) { ${versionFields} }
         }`,
        { w: workspace.id, v: version.id, s: solution, r: field?.revision ?? 0 },
      );
      update(data.saveSolutionIntake); goToReview();
    } catch (e) { setError(describeError(e)); } finally { setBusy(false); }
  }

  return <>
    {error && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
    {routeStep === 'step2' ? <EvidenceInspectorView artifacts={artifacts} endpoint={endpoint}
      workspace={workspace} version={version} update={update} readOnly={readOnly} openStep={openStep}
      offset={offset} setOffset={setOffset} upload={upload} busyUpload={busy} /> :
      <>
        <div className="page-heading"><div><h1>1. Solution Intake &amp; Evidence</h1>
          <p>Describe the solution and add any useful documents, tickets, or inventories.</p></div></div>
        <form onSubmit={save}>
          <section className="glass-panel panel-body brief">
            <h2>Solution &amp; desired capabilities</h2>
            <TextField label="Desired solution" value={solution} onChange={(event) => setSolution(event.target.value)}
              required multiline minRows={3} fullWidth inputProps={{ maxLength: 20000, readOnly }} />
          </section>
          <div className="intake-grid">
            <section className="glass-panel panel-body">
              <h2>Evidence upload</h2>
              <input ref={fileInput} type="file" hidden multiple aria-label="Select evidence files"
                accept=".pdf,.docx,.pptx,.xlsx,.csv,.md,.txt,.png,.jpg,.jpeg"
                onChange={(event) => { void upload(event.target.files); event.target.value = ''; }} />
              <button type="button" className={`dropzone ${dragging ? 'dragging' : ''}`}
                disabled={readOnly || busy} onClick={() => fileInput.current?.click()}
                onDragOver={(event) => { event.preventDefault(); if (!readOnly) setDragging(true); }}
                onDragLeave={() => setDragging(false)}
                onDrop={(event) => { event.preventDefault(); setDragging(false); void upload(event.dataTransfer.files); }}>
                <UploadCloud size={38} /><strong>{busy ? 'Uploading files…' : 'Drop files or browse'}</strong>
                <span>PDF, DOCX, PPTX, XLSX, CSV, MD, TXT, PNG, JPG · up to 20 MB per file</span>
              </button>
              {!readOnly && <div className="topology-actions" style={{ marginTop: 12, gap: 8 }}>
                <TextField label="Public website URL" size="small" value={publicWebsite}
                  onChange={(event) => setPublicWebsite(event.target.value)} inputProps={{ maxLength: 2048 }} />
                <Button type="button" disabled={busy || !publicWebsite.trim()} onClick={addWebsite}>Fetch public evidence</Button>
              </div>}
            </section>
            <section className="glass-panel panel-body">
              <h2>Ingestion queue</h2>
              {artifacts.length ? <div className="table-scroll"><table><thead><tr><th>File</th><th>Status</th></tr></thead>
                <tbody>{artifacts.map((item) => <tr key={item.id}><td>{item.file_name}</td>
                  <td><Status value={item.processing_status} />
                    {item.triage && <p className="artifact-triage">
                      {item.triage.classified_units} content sections · {item.triage.high_signal_units} high-signal · {item.triage.table_blocks} tables profiled
                      {!!item.triage.cover_units_skipped && ` · ${item.triage.cover_units_skipped} cover sections skipped`}
                    </p>}
                    {item.job_id && item.processing_status === 'running' && jobProgress[item.job_id] !== undefined &&
                      <progress max={100} value={jobProgress[item.job_id]} aria-label={`Progress for ${item.file_name}`} />}
                  </td></tr>)}</tbody></table></div> : <p className="empty">Uploaded files will appear here.</p>}
              <Pager offset={offset} count={artifacts.length} setOffset={setOffset} />
            </section>
          </div>
          <footer className="stage-footer">
            <Button type="submit" className="primary-action" variant="contained" endIcon={<ArrowRight size={18} />}
              disabled={busy || (!readOnly && !solution.trim())}>{readOnly ? 'Open evidence review' : 'Save and proceed to evidence review'}</Button>
          </footer>
        </form>
      </>}
  </>;
}
