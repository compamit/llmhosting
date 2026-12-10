import { useCallback, useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Alert, Button, Chip, CircularProgress, IconButton, TextField } from '@mui/material';
import { Box, ChevronRight, GitFork, LayoutGrid, LogOut, Menu, Workflow } from 'lucide-react';
import { ApiError, describeError, gql, jsonPost, request, versionFields, workspaceFields } from './api';
import type { Version, Workspace } from './api';
import { EvidenceWorkspace } from './EvidenceWorkspace';
import { AssessmentWorkspace } from './AssessmentWorkspace';

function go(path: string) {
  window.history.pushState({}, '', path);
  window.dispatchEvent(new PopStateEvent('popstate'));
}

function Login({ done }: { done: () => Promise<void> }) {
  const [registering, setRegistering] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const account = { username: fields.get('username'), password: fields.get('password') };
    setBusy(true); setError('');
    try {
      if (registering) await request('/api/v1/auth/register', jsonPost({ ...account, email: fields.get('email') }));
      await request('/api/v1/auth/login', jsonPost(account));
      await done();
    } catch (e) { setError(describeError(e)); } finally { setBusy(false); }
  }
  return <main className="auth-screen">
    <form className="glass-panel auth-card" onSubmit={submit}>
      <div className="brand-mark"><Box size={24} /></div>
      <h1>Enterprise LLM Architect</h1>
      <p>{registering ? 'Create your account' : 'Sign in to your assessment workspaces'}</p>
      {error && <Alert severity="error">{error}</Alert>}
      <TextField label="Username" name="username" required autoComplete="username" />
      {registering && <TextField label="Email" name="email" type="email" required autoComplete="email" />}
      <TextField label="Password" name="password" type="password" required
        autoComplete={registering ? 'new-password' : 'current-password'} />
      <Button className="primary-action" type="submit" variant="contained" disabled={busy}>
        {registering ? 'Create account' : 'Sign in'}
      </Button>
      <Button onClick={() => { setRegistering(!registering); setError(''); }}>
        {registering ? 'Back to sign in' : 'Create an account'}
      </Button>
    </form>
  </main>;
}

function Hub({ workspaces, created }: { workspaces: Workspace[]; created: (workspace: Workspace) => void }) {
  const [creating, setCreating] = useState(workspaces.length === 0);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    setBusy(true); setError('');
    try {
      const data = await gql<{ createWorkspace: Workspace }>(
        `mutation ($input: CreateWorkspaceInput!) { createWorkspace(input: $input) { ${workspaceFields} } }`,
        { input: { desiredSolution: values.get('solution'), name: values.get('name') || null } },
      );
      created(data.createWorkspace);
    } catch (e) { setError(describeError(e)); } finally { setBusy(false); }
  }
  return <main className="hub" id="main">
    <div className="page-heading"><div><h1>Workspaces</h1><p>Start or resume an enterprise assessment.</p></div>
      {!creating && <Button className="primary-action" variant="contained" onClick={() => setCreating(true)}>New assessment</Button>}
    </div>
    {creating && <form className="glass-panel hub-form" onSubmit={create}>
      <h2>New assessment</h2>
      {error && <Alert severity="error">{error}</Alert>}
      <TextField label="Desired solution" name="solution" multiline minRows={3} required
        inputProps={{ maxLength: 20000 }} />
      <TextField label="Workspace name (optional)" name="name" inputProps={{ maxLength: 150 }} />
      <Button className="primary-action" variant="contained" type="submit" disabled={busy}>Create workspace</Button>
    </form>}
    <div className="workspace-grid">
      {workspaces.map((workspace) => <button className="glass-panel workspace-card" key={workspace.id}
        onClick={() => go(`/workspace/${workspace.id}/step1`)}>
        <LayoutGrid size={20} /><strong>{workspace.name}</strong><Chip label={workspace.role} size="small" />
        <span>{workspace.desiredSolution}</span>
      </button>)}
    </div>
  </main>;
}

const steps = ['Solution Intake & Evidence', 'Evidence & Citations', 'Workload & Demand',
  'Constraints & SLOs', 'Model Stack & Routing', 'Pipeline & Infra Sizing',
  'Load & Failure Simulation', 'Lifecycle TCO & Approval'];

function Project({ workspace, routeStep }: { workspace: Workspace; routeStep: string }) {
  const [versions, setVersions] = useState<Version[]>([]);
  const [selectedVersion, selectVersion] = useState('');
  const [collapsed, setCollapsed] = useState(false);
  const [error, setError] = useState('');
  const [forking, setForking] = useState(false);
  const readOnly = workspace.role === 'reader';
  const version = versions.find((item) => item.id === selectedVersion);
  const url = (step: string) => `/workspace/${workspace.id}/${step}`;
  const stepNumber = Number(routeStep.slice(4));

  useEffect(() => {
    let active = true;
    gql<{ assessmentVersions: Version[] }>(
      `query ($id: UUID!) { assessmentVersions(workspaceId: $id) { ${versionFields} } }`, { id: workspace.id },
    ).then(({ assessmentVersions }) => {
      if (!active) return;
      setVersions(assessmentVersions); selectVersion(assessmentVersions[0]?.id ?? '');
    }, (e) => { if (active) setError(describeError(e)); });
    return () => { active = false; };
  }, [workspace.id]);

  const update = useCallback((value: Version) => setVersions((items) =>
    items.map((item) => item.id === value.id ? value : item)), []);

  async function fork() {
    if (!version) return;
    setError(''); setForking(true);
    try {
      const { forkAssessmentVersion } = await gql<{ forkAssessmentVersion: Version }>(
        `mutation($w: UUID!, $v: UUID!) { forkAssessmentVersion(workspaceId: $w, versionId: $v) { ${versionFields} } }`,
        { w: workspace.id, v: version.id },
      );
      setVersions((items) => [forkAssessmentVersion, ...items]); selectVersion(forkAssessmentVersion.id);
    } catch (e) { setError(describeError(e)); } finally { setForking(false); }
  }

  return <div className={`project ${collapsed ? 'collapsed' : ''}`}>
    <div className="project-bar">
      <IconButton aria-label={collapsed ? 'Expand assessment navigation' : 'Collapse assessment navigation'}
        onClick={() => setCollapsed(!collapsed)}><Menu size={19} /></IconButton>
      <Button onClick={() => go('/workspaces')}>Workspaces</Button><ChevronRight size={16} />
      <strong className="project-name">{workspace.name}</strong>
      <div className="project-tools">
        <label className="sr-only" htmlFor="version">Scenario version</label>
        <select id="version" value={selectedVersion} onChange={(e) => selectVersion(e.target.value)}>
          {versions.map((item) => <option value={item.id} key={item.id}>{item.versionLabel}</option>)}
        </select>
        {!readOnly && <Button variant="outlined" size="small" startIcon={<GitFork size={15} />}
          disabled={!version || forking} onClick={fork}>Fork scenario</Button>}
        <Chip label={workspace.role} size="small" />
      </div>
    </div>
    <aside className="side-nav">
      <nav aria-label="Assessment workflow">
        <p>Assessment workflow</p>
        <button className={routeStep === 'workflow' ? 'active' : ''} onClick={() => go(url('workflow'))}
          title="2D Workflow" aria-label="2D Workflow"><Workflow size={17} /><span>2D Workflow</span></button>
        {steps.map((label, i) => <button key={label} className={routeStep === `step${i + 1}` ? 'active' : ''}
          title={label} aria-label={`${i + 1}. ${label}`}
          aria-current={routeStep === `step${i + 1}` ? 'step' : undefined}
          onClick={() => go(url(`step${i + 1}`))}>
          <span className="step-index">{i + 1}</span><span>{label}</span>
        </button>)}
      </nav>
    </aside>
    <main className="project-main" id="main">
      {error && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
      {version && routeStep === 'workflow' ? <section>
        <div className="page-heading"><div><h1>Assessment workflow</h1><p>Open a stage to work on the selected scenario.</p></div></div>
        <ol className="workflow-list">{steps.map((label, i) => <li key={label}>
          <Button className="glass-panel" onClick={() => go(url(`step${i + 1}`))}>
            {i + 1}. {label}
          </Button></li>)}</ol>
      </section> : version && stepNumber >= 3 ? <AssessmentWorkspace workspace={workspace}
        version={version} versions={versions} step={stepNumber} key={version.id} /> :
        version ? <EvidenceWorkspace workspace={workspace} version={version} update={update}
        routeStep={routeStep} goToReview={() => go(url('step2'))} readOnly={readOnly}
        key={`${workspace.id}:${version.id}`} /> : !error && <CircularProgress aria-label="Loading assessment" />}
    </main>
  </div>;
}

export default function App() {
  const [path, setPath] = useState(window.location.pathname);
  const [workspaces, setWorkspaces] = useState<Workspace[]>();
  const [anonymous, setAnonymous] = useState(false);
  const [error, setError] = useState('');
  const load = useCallback(async () => {
    setError('');
    try {
      const result = await gql<{ myWorkspaces: Workspace[] }>(`{ myWorkspaces { ${workspaceFields} } }`);
      setWorkspaces(result.myWorkspaces); setAnonymous(false);
    } catch (e) {
      if (e instanceof ApiError && e.code === 'UNAUTHENTICATED') { setAnonymous(true); setWorkspaces(undefined); }
      else setError(describeError(e));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    const listener = () => setPath(window.location.pathname);
    window.addEventListener('popstate', listener);
    return () => window.removeEventListener('popstate', listener);
  }, []);
  if (anonymous) return <Login done={load} />;
  if (!workspaces) return <main className="auth-screen">{error ?
    <Alert severity="error" action={<Button onClick={load}>Retry</Button>}>{error}</Alert> :
    <CircularProgress aria-label="Loading workspace access" />}</main>;
  const match = path.match(/^\/workspace\/([^/]+)\/(step[1-8]|workflow)$/);
  const workspace = workspaces.find((item) => item.id === match?.[1]);
  return <div className="app-shell">
    <a className="skip-link" href="#main">Skip to content</a>
    <header className="global-header">
      <div className="brand-mark"><Box size={17} /></div><span>Enterprise LLM Architect</span>
      <Button startIcon={<LogOut size={16} />} onClick={async () => {
        try { await request('/api/v1/auth/logout', { method: 'POST' }); setAnonymous(true); setWorkspaces(undefined); }
        catch (e) { setError(describeError(e)); }
      }}>Sign out</Button>
    </header>
    {error && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
    {match && !workspace ? <main className="hub" id="main"><Alert severity="error">Workspace unavailable.</Alert>
      <Button onClick={() => go('/workspaces')}>Return to workspaces</Button></main> :
      workspace ? <Project key={workspace.id} workspace={workspace} routeStep={match![2]} /> :
      <Hub workspaces={workspaces} created={(item) => {
        setWorkspaces([item, ...workspaces]); go(`/workspace/${item.id}/step1`);
      }} />}
  </div>;
}
