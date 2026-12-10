import { useCallback, useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Alert, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, TextField } from '@mui/material';
import { ArrowRight, Check, Download, FileSearch, FileText, Search, UploadCloud } from 'lucide-react';
import { artifactPath, describeError, gql, request, versionFields } from './api';
import type { Artifact, EvidenceReference, Version, Workspace } from './api';

interface Props {
  workspace: Workspace;
  version: Version;
  update: (version: Version) => void;
  routeStep: string;
  goToReview: () => void;
  readOnly: boolean;
}

const STATUS: Record<string, string> = {
  queued: 'Queued', running: 'Extracting', retrying: 'Retrying', succeeded: 'Completed', failed: 'Failed',
  evidence_backed: 'Evidence-backed', user_overridden: 'User overridden', extracted: 'Extracted',
  pending_confirmation: 'Pending confirmation',
};

function Status({ value }: { value: string }) {
  return <Chip className={`status status-${value}`} label={STATUS[value] ?? value} size="small" />;
}

function excerptText(value: unknown): string {
  if (typeof value === 'string') return value;
  if (Array.isArray(value)) return value.map((item) => item == null ? '' : String(item)).join(' | ');
  return value == null ? '' : JSON.stringify(value);
}

function location(locator: Record<string, unknown>) {
  return Object.entries(locator).filter(([name]) => name !== 'bbox')
    .map(([key, value]) => `${key.replaceAll('_', ' ')} ${String(value)}`).join(' · ');
}

export function EvidenceWorkspace({ workspace, version, update, routeStep, goToReview, readOnly }: Props) {
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [jobProgress, setJobProgress] = useState<Record<string, number>>({});
  const field = version.dagState.step1?.desired_solution;
  const [solution, setSolution] = useState(typeof field?.value === 'string' ? field.value : workspace.desiredSolution);
  const fileInput = useRef<HTMLInputElement>(null);
  const streams = useRef(new Map<string, EventSource>());
  const endpoint = artifactPath(workspace.id);
  const refresh = useCallback(async () => {
    try { setArtifacts(await request<Artifact[]>(`${endpoint}?offset=${offset}`)); }
    catch (e) { setError(describeError(e)); }
  }, [endpoint, offset]);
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
        try { await request(endpoint, { method: 'POST', body: form }); }
        catch (e) { errors.push(`${file.name}: ${describeError(e)}`); }
      }
      if (offset !== 0) setOffset(0);
      else await refresh();
      if (errors.length) setError(errors.join(' · '));
    } finally { setBusy(false); }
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
    {routeStep === 'step2' ? <CitationReview artifacts={artifacts} endpoint={endpoint}
      workspace={workspace} version={version} update={update} readOnly={readOnly}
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
                accept=".pdf,.docx,.xlsx,.csv,.md,.txt,.png,.jpg,.jpeg"
                onChange={(event) => { void upload(event.target.files); event.target.value = ''; }} />
              <button type="button" className={`dropzone ${dragging ? 'dragging' : ''}`}
                disabled={readOnly || busy} onClick={() => fileInput.current?.click()}
                onDragOver={(event) => { event.preventDefault(); if (!readOnly) setDragging(true); }}
                onDragLeave={() => setDragging(false)}
                onDrop={(event) => { event.preventDefault(); setDragging(false); void upload(event.dataTransfer.files); }}>
                <UploadCloud size={38} /><strong>{busy ? 'Uploading files…' : 'Drop files or browse'}</strong>
                <span>PDF, DOCX, XLSX, CSV, MD, TXT, PNG, JPG · up to 20 MB per file</span>
              </button>
            </section>
            <section className="glass-panel panel-body">
              <h2>Ingestion queue</h2>
              {artifacts.length ? <div className="table-scroll"><table><thead><tr><th>File</th><th>Status</th></tr></thead>
                <tbody>{artifacts.map((item) => <tr key={item.id}><td>{item.file_name}</td>
                  <td><Status value={item.processing_status} />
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

function Pager({ offset, count, setOffset }: { offset: number; count: number; setOffset: (offset: number) => void }) {
  if (offset === 0 && count < 100) return null;
  return <div className="pager"><Button disabled={!offset} onClick={() => setOffset(offset - 100)}>Previous</Button>
    <span>Page {offset / 100 + 1}</span>
    <Button disabled={count < 100} onClick={() => setOffset(offset + 100)}>Next</Button></div>;
}

function CitationReview({ artifacts, endpoint, workspace, version, update, readOnly, offset, setOffset, upload, busyUpload }: {
  artifacts: Artifact[]; endpoint: string; workspace: Workspace; version: Version;
  update: (version: Version) => void; readOnly: boolean; offset: number; setOffset: (offset: number) => void;
  upload: (files: FileList | null) => Promise<void>; busyUpload: boolean;
}) {
  const [sourceId, setSourceId] = useState('');
  const [referenceId, setReferenceId] = useState('');
  const [result, setResult] = useState<{ key: string; rows: EvidenceReference[] }>();
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(0);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [dialog, setDialog] = useState(false);
  const [value, setValue] = useState('');
  const [rationale, setRationale] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const source = artifacts.find((item) => item.id === sourceId) ?? artifacts[0];
  const filter = query.trim();
  const key = `${source?.id ?? ''}:${source?.processing_status ?? ''}:${page}:${filter}`;
  const rows = result?.key === key ? result.rows : [];
  const selection = rows.find((item) => item.id === referenceId) ?? rows[0];
  const reviews = version.dagState.step2?.reviews ?? {};
  const selectedReview = selection ? reviews[selection.id] : undefined;

  useEffect(() => {
    if (!source || source.processing_status !== 'succeeded') return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      request<EvidenceReference[]>(
        `${endpoint}/${source.id}/references?offset=${page}&q=${encodeURIComponent(filter)}`,
        { signal: controller.signal },
      ).then((items) => { if (!controller.signal.aborted) setResult({ key, rows: items }); },
        (e) => { if (!controller.signal.aborted) setError(describeError(e)); });
    }, filter ? 220 : 0);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [source?.id, source?.processing_status, endpoint, page, filter, key]);

  async function review(overrideValue?: string) {
    if (!selection) return;
    setBusy(true); setError('');
    try {
      const result = await gql<{ confirmEvidenceClaim: Version }>(
        `mutation($w:UUID!, $v:UUID!, $ref:UUID!, $revision:Int!, $value:String, $why:String) {
          confirmEvidenceClaim(workspaceId:$w, versionId:$v, referenceId:$ref, expectedRevision:$revision,
            overrideValue:$value, rationale:$why) { ${versionFields} }
        }`,
        { w: workspace.id, v: version.id, ref: selection.id, revision: selectedReview?.revision ?? 0,
          value: overrideValue, why: overrideValue === undefined ? undefined : rationale },
      );
      update(result.confirmEvidenceClaim); setDialog(false);
    } catch (e) { setError(describeError(e)); } finally { setBusy(false); }
  }

  return <section>
    <div className="page-heading"><div><h1>2. Evidence Review &amp; Citation Inspector</h1>
      <p>Review extracted values against their source in {version.versionLabel}.</p></div></div>
    {error && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
    <div className="review-grid">
      <section className="glass-panel review-panel">
        <h2>Source evidence</h2>
        <div className="review-body source-list">
          {!artifacts.length && <p className="empty">Add evidence to review source citations.</p>}
          {artifacts.map((item) => <button key={item.id} className={`source-button ${source?.id === item.id ? 'selected' : ''}`}
            aria-pressed={source?.id === item.id} onClick={() => { setSourceId(item.id); setReferenceId(''); setPage(0); setError(''); }}>
            <FileText size={17} /><span><strong>{item.file_name}</strong><Status value={item.processing_status} /></span>
          </button>)}
          <Pager offset={offset} count={artifacts.length} setOffset={(next) => { setOffset(next); setPage(0); }} />
          {!readOnly && <><input ref={input} type="file" aria-label="Add evidence files" hidden multiple
            accept=".pdf,.docx,.xlsx,.csv,.md,.txt,.png,.jpg,.jpeg"
            onChange={(event) => { void upload(event.target.files); event.target.value = ''; }} />
            <Button disabled={busyUpload} onClick={() => input.current?.click()} variant="outlined" startIcon={<UploadCloud size={16} />}>
              Add evidence</Button></>}
        </div>
      </section>
      <section className="glass-panel review-panel">
        <h2>Extracted values</h2>
        <div className="review-body">
          <TextField label="Search source excerpts" fullWidth size="small" value={query}
            onChange={(e) => { setQuery(e.target.value); setPage(0); }} slotProps={{ input: { endAdornment: <Search size={16} /> } }} />
          <div className="reference-list">
            {rows.map((entry) => <button key={entry.id} className={`reference-button ${selection?.id === entry.id ? 'selected' : ''}`}
              aria-pressed={selection?.id === entry.id} onClick={() => setReferenceId(entry.id)}>
              <div><span className="locator">{location(entry.locator)}</span>
                <Status value={reviews[entry.id]?.status ?? (entry.extracted_claim.value == null ? 'pending_confirmation' : 'extracted')} /></div>
              <span>{excerptText(reviews[entry.id]?.value ?? entry.extracted_claim.value) || 'Image source'}</span>
            </button>)}
            {!rows.length && <p className="empty">{!source ? 'Select a source to inspect.' :
              source.processing_status === 'failed' ? 'Extraction failed for this source.' :
              source.processing_status !== 'succeeded' ? 'Extraction is in progress.' :
              result?.key === key ? 'No matching excerpts.' : 'Loading excerpts…'}</p>}
          </div>
          <Pager offset={page} count={rows.length} setOffset={setPage}/>
        </div>
      </section>
      <section className="glass-panel review-panel">
        <h2>Citation &amp; snippet</h2>
        <div className="review-body inspector">
          {selection && source ? <>
            <strong>{source.file_name}</strong>
            <span className="locator">{location(selection.locator)}</span>
            <pre>{selection.extracted_quote ?? 'This citation identifies an image in the original source.'}</pre>
            {selectedReview && <><Status value={selectedReview.status} />
              <p className="review-value">{excerptText(selectedReview.value)}</p>
              {selectedReview.rationale && <p>{selectedReview.rationale}</p>}</>}
            <Button component="a" href={`${endpoint}/${source.id}/content`} startIcon={<Download size={16} />}>Download source</Button>
            {!readOnly && <div className="review-actions">
              <Button className="primary-action" variant="contained" startIcon={<Check size={16} />} disabled={busy ||
                selection.extracted_claim.value == null || selectedReview?.status === 'evidence_backed'}
                onClick={() => { void review(); }}>Confirm provenance</Button>
              <Button variant="outlined" disabled={busy} onClick={() => {
                setValue(excerptText(selectedReview?.value ?? selection.extracted_claim.value));
                setRationale(''); setDialog(true);
              }}>Override value</Button>
            </div>}
          </> : <p className="empty"><FileSearch size={16} /> Select an extracted value to inspect its source.</p>}
        </div>
      </section>
    </div>
    <Dialog open={dialog} onClose={() => { if (!busy) setDialog(false); }} fullWidth maxWidth="sm">
      <form onSubmit={(e) => { e.preventDefault(); void review(value); }}>
        <DialogTitle>Override evidence value</DialogTitle>
        <DialogContent className="dialog-fields">
          {error && <Alert severity="error">{error}</Alert>}
          <TextField label="Reviewed value" value={value} onChange={(e) => setValue(e.target.value)}
            required multiline minRows={2} inputProps={{ maxLength: 12000 }} fullWidth />
          <TextField label="Rationale" value={rationale} onChange={(e) => setRationale(e.target.value)}
            required multiline minRows={2} inputProps={{ maxLength: 2000 }} fullWidth />
        </DialogContent>
        <DialogActions><Button disabled={busy} onClick={() => setDialog(false)}>Cancel</Button>
          <Button type="submit" variant="contained" disabled={busy || !value.trim() || !rationale.trim()}>Save override</Button>
        </DialogActions>
      </form>
    </Dialog>
  </section>;
}
