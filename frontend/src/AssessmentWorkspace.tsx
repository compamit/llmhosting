import { lazy, Suspense, useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Alert, Button, Chip } from '@mui/material';
import { describeError, jsonPost, request } from './api';
import { GraphRecommendationSummary, WorkloadEvidence, type GraphRecommendation } from './WorkloadEvidence';
import type { Version, Workspace } from './api';
import { startingInputs, type Assessment, type PlanInputs } from './assessmentModel';
import { DeploymentComparison } from './components/DeploymentComparison';
import { Panel } from './components/assessment/AssessmentFields';
import { AssessmentEditor } from './components/assessment/AssessmentEditor';
import { ReadinessControls } from './components/assessment/ReadinessControls';

const Cluster3DView = lazy(() => import('./components/Cluster3DView'));

const headings: Record<number, [string, string]> = {
  3: ['Workload & Demand', 'Define the task, request pattern, and context budget for low, expected, and peak demand.'],
  4: ['Constraints & SLOs', 'Record the processing boundary and service objectives.'],
  5: ['Model Stack & Routing', 'Choose a deployment candidate and record its policy eligibility.'],
  6: ['Pipeline & Infrastructure Sizing', 'Size inference and supporting infrastructure using the saved demand assumptions.'],
  7: ['Load & Failure Validation', 'Compare measured benchmark scenarios with required capacity and latency.'],
  8: ['Lifecycle TCO & Approval', 'Compare deployment scenarios, export the proposal, and validate readiness.'],
};

export function AssessmentWorkspace({ workspace, version, versions, step, view }: {
  workspace: Workspace; version: Version; versions: Version[]; step: number; view?: 'topology' | 'diff';
}) {
  const endpoint = `/api/v1/workspaces/${workspace.id}`;
  const resource = `${endpoint}/versions/${version.id}/assessment`;
  const initial = () => startingInputs(String(version.dagState.step1?.desired_solution?.value ?? workspace.desiredSolution));
  const [draft, setDraft] = useState<PlanInputs>(initial);
  const [saved, setSaved] = useState<Assessment>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [selectedEvidence, setSelectedEvidence] = useState<Record<string, string>>({});
  const [modelAdvice, setModelAdvice] = useState<GraphRecommendation>();
  const [title, description] = view === 'topology'
    ? ['3D Topology', 'Inspect the infrastructure components in the saved deployment scenario.']
    : view === 'diff' ? ['Scenario Diff', 'Compare the saved scenarios using their available cost and performance evidence.']
    : headings[step];
  const readOnly = workspace.role === 'reader';
  const reload = async () => {
    const loaded = await request<Assessment>(resource);
    setSaved(loaded);
    if (loaded.plan) setDraft(loaded.plan.inputs);
  };
  useEffect(() => {
    let active = true;
    request<Assessment>(resource).then((value) => {
      if (active) { setSaved(value); if (value.plan) setDraft(value.plan.inputs); }
    }, (e) => { if (active) setError(describeError(e)); });
    return () => { active = false; };
  }, [resource]);
  useEffect(() => {
    if (step !== 5) return;
    const controller = new AbortController();
    request<{ graph_recommendation?: GraphRecommendation }>(`${endpoint}/versions/${version.id}/workload-proposal`,
      { signal: controller.signal })
      .then((record) => { if (!controller.signal.aborted) setModelAdvice(record.graph_recommendation); }, () => {});
    return () => controller.abort();
  }, [endpoint, step, version.id]);
  async function save(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError(''); setMessage('');
    try {
      const next = await request<Assessment>(resource, jsonPost({
        expected_revision: saved?.plan?.revision ?? 0, inputs: draft,
        selected_proposals: Object.values(selectedEvidence),
      }));
      setSaved(next); setSelectedEvidence({}); setMessage(`Calculated and saved revision ${next.plan?.revision}.`);
      window.dispatchEvent(new Event('assessment-saved'));
    } catch (e) { setError(describeError(e)); } finally { setBusy(false); }
  }
  return <section>
    <div className="page-heading"><div><h1>{!view && `${step}. `}{title}</h1><p>{description}</p></div>
      {saved?.approval && <Chip label="Approved" color="success" />}
    </div>
    {error && <Alert severity="error" onClose={() => setError('')}>{error}
      <Button onClick={() => { setError(''); reload().catch((e) => setError(describeError(e))); }}>Reload</Button>
    </Alert>}
    {message && step <= 6 && <Alert severity="success" onClose={() => setMessage('')}>{message}</Alert>}
    {saved?.plan?.stale && <Alert severity="warning">Evidence or intake changed. Recalculate the scenario before using the previous estimate.</Alert>}
    {step === 3 && saved && <WorkloadEvidence workspaceId={workspace.id} versionId={version.id} inputs={draft}
      onApply={(value, choices) => { setDraft(value); setSelectedEvidence((previous) => ({ ...previous, ...choices })); }}
      evidence={saved.plan?.workload_evidence} readOnly={readOnly || !!saved.approval} />}
    {step === 3 && Object.keys(selectedEvidence).length > 0 && <Button onClick={() => setSelectedEvidence({})}>
      Keep draft values and clear newly applied citation links
    </Button>}
    {(step === 6 || step === 8) && saved?.plan && <DeploymentComparison
      endpoint={`${endpoint}/versions/${version.id}`} revision={saved.plan.revision} />}
    {step === 5 && modelAdvice && (modelAdvice.model_stack || modelAdvice.hosting_track) &&
      <Panel title="Model stack from enterprise evidence">
        <GraphRecommendationSummary suggested={modelAdvice} />
        {!readOnly && !saved?.approval && modelAdvice.hosting_track === 'self_hosted' && draft.mode !== 'self_hosted' &&
          <Button variant="outlined" onClick={() => setDraft({ ...draft, mode: 'self_hosted', availability_confirmed: false })}>
            Use self-managed hosting in draft
          </Button>}
      </Panel>}
    {saved ? (view === 'topology' ?
      saved.plan && !saved.plan.stale ? <Suspense fallback={<p role="status">Loading topology…</p>}>
        <Cluster3DView result={saved.plan.result} mode={saved.plan.inputs.mode} />
      </Suspense> : <Alert severity="info">Calculate and save a current sizing plan in Step 6 to view the topology.</Alert>
      : step <= 6 ?
      <AssessmentEditor step={step} draft={draft} setDraft={setDraft} saved={saved}
        preferredTier={modelAdvice?.preferred_tier}
        onSave={save} busy={busy} readOnly={readOnly} /> :
      saved.plan && !saved.plan.stale ? <ReadinessControls endpoint={endpoint} version={version} saved={saved} readOnly={readOnly}
        admin={workspace.role === 'admin'} step={step} versions={versions} comparisonOnly={view === 'diff'}
        onApproval={() => { reload().catch((e) => setError(describeError(e))); }} /> :
        <Alert severity="info">Calculate and save a scenario in Steps 3–6 before validation or export.</Alert>) :
      !error && <p role="status">Loading scenario…</p>}
  </section>;
}
