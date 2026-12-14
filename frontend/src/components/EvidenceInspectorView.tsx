import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, TextField } from '@mui/material';
import { Check, Download, FileSearch, FileText, Search, UploadCloud } from 'lucide-react';
import { describeError, gql, jsonPost, request, versionFields } from '../api';
import type { Artifact, EvidenceReference, Version, Workspace } from '../api';
import { Pager, Status } from './EvidenceDisplay';
import { KnowledgeStatus } from './KnowledgeStatus';
import type { ReviewGraphEdge, ReviewGraphNode } from './KnowledgeGraphView';

const KnowledgeGraphView = lazy(() => import('./KnowledgeGraphView'));
type Citation = { artifact_id: string; reference_id: string; file_name: string; locator: Record<string, unknown> };
type Review = { revision: number; raw_count: number; ready: boolean; graph_node_count?: number;
  cards: { id: string; title: string; value: string; request?: string; eligible: boolean; confirmed: boolean;
    source_ref_ids: string[]; confidence_score: number; status: string; pillar: string }[];
  pillar_gaps: { pillar: string; request: string; planning_assumption?: string | null; confidence_score?: number | null }[];
  nodes: ReviewGraphNode[]; edges: ReviewGraphEdge[]; sources: Record<string, Citation>;
};

function excerptText(value: unknown): string {
  if (typeof value === 'string') return value;
  if (Array.isArray(value)) return value.map((item) => item == null ? '' : String(item)).join(' | ');
  return value == null ? '' : JSON.stringify(value);
}

function location(locator: Record<string, unknown>) {
  const order = ['page', 'slide', 'scan', 'block', 'section_block', 'sheet', 'table', 'row', 'cell', 'image', 'ocr_line'];
  const rank = (key: string) => order.includes(key) ? order.indexOf(key) : order.length;
  return Object.entries(locator).filter(([name]) => !['bbox', 'image_box'].includes(name))
    .sort(([left], [right]) => rank(left) - rank(right))
    .map(([key, value]) => `${key.replaceAll('_', ' ')} ${String(value)}`).join(' · ');
}

export default function EvidenceInspectorView({ artifacts, endpoint, workspace, version, update, readOnly, offset, setOffset, upload, busyUpload,
  openStep }: {
  artifacts: Artifact[]; endpoint: string; workspace: Workspace; version: Version;
  update: (version: Version) => void; readOnly: boolean; offset: number; setOffset: (offset: number) => void;
  upload: (files: FileList | null) => Promise<void>; busyUpload: boolean;
  openStep: (step: string) => void;
}) {
  const [sourceId, setSourceId] = useState('');
  const [referenceId, setReferenceId] = useState('');
  const [linked, setLinked] = useState<Citation>();
  const [showGraph, setShowGraph] = useState(false);
  const [auditOpen, setAuditOpen] = useState(false);
  const [decisionReview, setDecisionReview] = useState<Review>();
  const [batching, setBatching] = useState(false);
  const [result, setResult] = useState<{ key: string; rows: EvidenceReference[] }>();
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(0);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [dialog, setDialog] = useState(false);
  const [value, setValue] = useState('');
  const [rationale, setRationale] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const source = linked ? { id: linked.artifact_id, file_name: linked.file_name, processing_status: 'succeeded' }
    : artifacts.find((item) => item.id === sourceId) ?? artifacts[0];
  const filter = query.trim();
  const key = `${source?.id ?? ''}:${source?.processing_status ?? ''}:${page}:${filter}:${linked?.reference_id ?? ''}`;
  const rows = result?.key === key ? result.rows : [];
  const selection = rows.find((item) => item.id === referenceId) ?? rows[0];
  const reviews = version.dagState.step2?.reviews ?? {};
  const selectedReview = selection ? reviews[selection.id] : undefined;
  const reviewEndpoint = `/api/v1/workspaces/${workspace.id}/versions/${version.id}/evidence`;

  useEffect(() => {
    const controller = new AbortController();
    async function refresh() {
      try {
        const data = await request<Review>(`${reviewEndpoint}/review`, { signal: controller.signal });
        if (!controller.signal.aborted) setDecisionReview(data);
      } catch (e) { if (!controller.signal.aborted) setError(describeError(e)); }
    }
    void refresh();
    const timer = window.setInterval(refresh, 4000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [reviewEndpoint]);

  useEffect(() => {
    if (!auditOpen || !source || source.processing_status !== 'succeeded') return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      request<EvidenceReference[]>(
        `${endpoint}/${source.id}/references?offset=${page}&q=${encodeURIComponent(filter)}${linked ? `&reference_id=${linked.reference_id}` : ''}`,
        { signal: controller.signal },
      ).then((items) => { if (!controller.signal.aborted) setResult({ key, rows: items }); },
        (e) => { if (!controller.signal.aborted) setError(describeError(e)); });
    }, filter ? 220 : 0);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [auditOpen, source?.id, source?.processing_status, endpoint, page, filter, key, linked]);

  function openCitation(citation: Citation) {
    setLinked(citation); setSourceId(citation.artifact_id); setReferenceId(citation.reference_id);
    setQuery(''); setPage(0); setAuditOpen(true);
  }

  async function confirmFacts() {
    if (!decisionReview) return;
    setBatching(true); setError('');
    try {
      await request(`${reviewEndpoint}/confirm-batch`, jsonPost({ expected_revision: decisionReview.revision }));
      setDecisionReview(await request<Review>(`${reviewEndpoint}/review`));
    } catch (e) { setError(describeError(e)); } finally { setBatching(false); }
  }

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
    <KnowledgeStatus workspaceId={workspace.id} versionId={version.id} readOnly={readOnly} />
    {!decisionReview?.ready && <p role="status">Decision cards appear after evidence is compiled.</p>}
    {decisionReview?.ready && <>
      {[true, false].map((needsInput) => <section key={String(needsInput)} className="glass-panel panel-body brief">
        <h2>{needsInput ? 'Needs your input' : 'Synthesized facts'}</h2>
        {needsInput && !!decisionReview.pillar_gaps?.length && <details>
          <summary>Evidence coverage gaps</summary>
          <ul>{decisionReview.pillar_gaps.map((gap) => <li key={gap.pillar}>
            <strong>{gap.pillar.replaceAll('_', ' ')}</strong> · {gap.request}
            {gap.planning_assumption && <p>Planning assumption ({gap.confidence_score}% evidence score). {gap.planning_assumption}</p>}
          </li>)}</ul>
        </details>}
        {!needsInput && !readOnly && <Button variant="contained" onClick={confirmFacts}
          disabled={batching || !decisionReview.cards.some((card) => card.eligible && !card.confirmed)}>
          Confirm all high-confidence facts
        </Button>}
        <div className="decision-grid">{decisionReview.cards.filter((card) => !!card.request === needsInput).map((card) =>
          <article key={card.id} className="glass-panel panel-body">
            <h3>{card.title}</h3>
            <small>{card.pillar.replaceAll('_', ' ')}{card.confidence_score > 0 && ` · ${card.confidence_score}% evidence score`}</small>
            {card.value && <p>{card.value}</p>}{card.request && <p>{card.request}</p>}
            {card.request && ['headcount', 'tokens', 'residency'].includes(card.id) &&
              <Button onClick={() => openStep(card.id === 'residency' ? 'step4' : 'step3')}>
                {card.id === 'residency' ? 'Review constraints' : 'Review workload'}
              </Button>}
            {card.confirmed && <Status value="evidence_backed" />}
            {!!card.source_ref_ids.filter((id) => decisionReview.sources[id]).length && <details>
              <summary>View sources</summary>
              <ul>{card.source_ref_ids.flatMap((id) => {
                const citation = decisionReview.sources[id];
                return citation ? [<li key={id}><Button onClick={() => openCitation(citation)}>
                  {citation.file_name} · {location(citation.locator)}
                </Button></li>] : [];
              })}</ul>
            </details>}
          </article>)}</div>
      </section>)}
      <Button aria-pressed={showGraph} onClick={() => setShowGraph(!showGraph)}>Visualize knowledge graph</Button>
      {showGraph && <Suspense fallback={<p role="status">Loading graph…</p>}>
        <KnowledgeGraphView nodes={decisionReview.nodes} edges={decisionReview.edges} total={decisionReview.graph_node_count}
          inspect={(ids) => {
            const citation = ids.map((id) => decisionReview.sources[id]).find(Boolean);
            if (citation) openCitation(citation);
          }} />
      </Suspense>}
    </>}
    <details className="glass-panel panel-body brief" open={auditOpen}
      onToggle={(event) => setAuditOpen(event.currentTarget.open)}>
      <summary>Raw source snippets{decisionReview ? ` (${decisionReview.raw_count.toLocaleString()})` : ''}</summary>
    <div className="review-grid">
      <section className="glass-panel review-panel">
        <h2>Source evidence</h2>
        <div className="review-body source-list">
          {!artifacts.length && <p className="empty">Add evidence to review source citations.</p>}
          {artifacts.map((item) => <button key={item.id} className={`source-button ${source?.id === item.id ? 'selected' : ''}`}
            aria-pressed={source?.id === item.id} onClick={() => { setLinked(undefined); setSourceId(item.id); setReferenceId(''); setPage(0); setError(''); }}>
            <FileText size={17} /><span><strong>{item.file_name}</strong><Status value={item.processing_status} /></span>
          </button>)}
          <Pager offset={offset} count={artifacts.length} setOffset={(next) => { setOffset(next); setPage(0); }} />
          {!readOnly && <><input ref={input} type="file" aria-label="Add evidence files" hidden multiple
        accept=".pdf,.docx,.pptx,.xlsx,.csv,.md,.txt,.png,.jpg,.jpeg"
            onChange={(event) => { void upload(event.target.files); event.target.value = ''; }} />
            <Button disabled={busyUpload} onClick={() => input.current?.click()} variant="outlined" startIcon={<UploadCloud size={16} />}>
              Add evidence</Button></>}
        </div>
      </section>
      <section className="glass-panel review-panel">
        <h2>Extracted values</h2>
        <div className="review-body">
          <TextField label="Search source excerpts" fullWidth size="small" value={query}
            onChange={(e) => { setLinked(undefined); setQuery(e.target.value); setPage(0); }} slotProps={{ input: { endAdornment: <Search size={16} /> } }} />
          <div className="reference-list">
            {rows.map((entry) => <button key={entry.id} className={`reference-button ${selection?.id === entry.id ? 'selected' : ''}`}
              aria-pressed={selection?.id === entry.id} onClick={() => setReferenceId(entry.id)}>
              <div><span className="locator">{location(entry.locator)}</span>
                <Status value={reviews[entry.id]?.status ?? entry.extracted_claim.status ??
                  (entry.extracted_claim.value == null ? 'pending_confirmation' : 'extracted')} /></div>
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
            {selection.extracted_claim.preview_id && <figure className="citation-preview">
              <img alt="Visual evidence preview" src={`${endpoint}/${source.id}/references/${selection.id}/preview`} />
              {Array.isArray(selection.locator.image_box) && (() => {
                const [left, top, right, bottom] = selection.locator.image_box as number[];
                return <span aria-hidden="true" className="ocr-highlight" style={{
                  left: `${left * 100}%`, top: `${top * 100}%`,
                  width: `${(right - left) * 100}%`, height: `${(bottom - top) * 100}%`,
                }} />;
              })()}
            </figure>}
            {selection.extracted_claim.kind === 'ocr_text' &&
              <span className="locator">OCR transcription · {Math.round((selection.extracted_claim.confidence ?? 0) * 100)}% engine confidence</span>}
            <pre>{selection.extracted_quote ?? 'This citation identifies an image in the original source.'}</pre>
            {!!Object.keys(selection.extracted_claim.context ?? {}).length && <details open>
              <summary>Surrounding context</summary>
              <dl>{Object.entries(selection.extracted_claim.context ?? {}).map(([key, value]) =>
                <div key={key}><dt>{key.replaceAll('_', ' ')}</dt><dd>{value}</dd></div>)}</dl>
            </details>}
            {selection.extracted_claim.interpretation && <section aria-label="Image interpretation">
              <strong>Image interpretation · {selection.extracted_claim.interpretation.category}</strong>
              <p>{selection.extracted_claim.interpretation.summary}</p>
              <ul>{selection.extracted_claim.interpretation.observations.map((value, index) =>
                <li key={index}>{value}</li>)}</ul>
            </section>}
            {selection.extracted_claim.vision_status === 'provider_unavailable' &&
              <p>Image interpretation was unavailable. OCR results are listed separately.</p>}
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
    </details>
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
