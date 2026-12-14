import { lazy, Suspense, useCallback, useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Alert, Button, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, TextField } from '@mui/material';
import { Box, LayoutGrid, LogOut, Trash2 } from 'lucide-react';
import { ApiError, describeError, gql, jsonPost, request, versionFields, workspaceFields } from './api';
import type { Version, Workspace } from './api';
import { EvidenceWorkspace } from './EvidenceWorkspace';
import { AssessmentWorkspace } from './AssessmentWorkspace';
import { AppShell } from './components/layout/AppShell';
import GovernanceView from './components/GovernanceView';

const DagCanvasView = lazy(() => import('./components/DagCanvasView'));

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

function Hub({ workspaces, created, onDeleted, onCleanupPending }: {
  workspaces: Workspace[];
  created: (workspace: Workspace) => void;
  onDeleted: (id: string) => void;
  onCleanupPending: (id: string) => void;
}) {
  const [creating, setCreating] = useState(false);
  const showCreate = creating || workspaces.length === 0;
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState<Workspace>();
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState('');

  async function confirmDelete() {
    if (!deleting) return;
    setDeleteBusy(true); setDeleteError('');
    try {
      await gql<{ deleteWorkspace: boolean }>(
        'mutation ($id: UUID!) { deleteWorkspace(workspaceId: $id) }', { id: deleting.id },
      );
      onDeleted(deleting.id);
      setDeleting(undefined);
    } catch (e) {
      if (e instanceof ApiError && e.code === 'WORKSPACE_CLEANUP_FAILED') onCleanupPending(deleting.id);
      setDeleteError(describeError(e));
    } finally {
      setDeleteBusy(false);
    }
  }
  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    setBusy(true); setError('');
    try {
      const data = await gql<{ createWorkspace: Workspace }>(
        `mutation ($input: CreateWorkspaceInput!) { createWorkspace(input: $input) { ${workspaceFields} } }`,
        { input: { desiredSolution: values.get('solution'), name: values.get('name') || null,
          orgName: values.get('organization') || null, websiteUrl: values.get('website') || null,
          industry: values.get('industry') || null, subIndustry: values.get('subIndustry') || null,
          targetRegion: values.get('targetRegion') || null } },
      );
      created(data.createWorkspace);
    } catch (e) { setError(describeError(e)); } finally { setBusy(false); }
  }
  return <main className="hub" id="main">
    <div className="page-heading"><div><h1>Workspaces</h1><p>Start or resume an enterprise assessment.</p></div>
      {!showCreate && <Button className="primary-action" variant="contained" onClick={() => setCreating(true)}>New assessment</Button>}
    </div>
    {showCreate && <form className="glass-panel hub-form" onSubmit={create}>
      <h2>New assessment</h2>
      {error && <Alert severity="error">{error}</Alert>}
      <TextField label="Desired solution" name="solution" multiline minRows={3} required
        inputProps={{ maxLength: 20000 }} />
      <TextField label="Workspace name (optional)" name="name" inputProps={{ maxLength: 150 }} />
      <details><summary>Enterprise context (optional)</summary>
        <div className="assessment-form" style={{ marginTop: 12 }}>
          <TextField label="Organization name" name="organization" inputProps={{ maxLength: 150 }} />
          <TextField label="Public website URL" name="website" type="url" inputProps={{ maxLength: 2048 }} />
          <TextField label="Industry" name="industry" inputProps={{ maxLength: 100 }} />
          <TextField label="Target processing region" name="targetRegion" inputProps={{ maxLength: 100 }} />
          <TextField label="Sub-industry" name="subIndustry" inputProps={{ maxLength: 100 }} />
        </div>
      </details>
      <Button className="primary-action" variant="contained" type="submit" disabled={busy}>Create workspace</Button>
    </form>}
    <div className="workspace-grid">
      {workspaces.map((workspace) => <div className="glass-panel workspace-tile" key={workspace.id}>
        <button className="workspace-card" disabled={workspace.deletionPending}
          onClick={() => go(`/workspace/${workspace.id}/step1`)}>
          <LayoutGrid size={20} /><strong>{workspace.name}</strong>
          <Chip label={workspace.deletionPending ? 'Deletion pending' : workspace.role} size="small" />
          <span>{workspace.desiredSolution}</span>
        </button>
        {workspace.role === 'admin' && <Button color="error" startIcon={<Trash2 size={16} />}
          aria-label={`${workspace.deletionPending ? 'Retry deletion for' : 'Delete'} ${workspace.name}`}
          onClick={() => { setDeleting(workspace); setDeleteError(''); }}>
          {workspace.deletionPending ? 'Retry deletion' : 'Delete workspace'}
        </Button>}
      </div>)}
    </div>
    <Dialog open={Boolean(deleting)} onClose={deleteBusy ? undefined : () => setDeleting(undefined)}>
      <DialogTitle>Delete workspace?</DialogTitle>
      <DialogContent>
        <p>Permanently delete <strong>{deleting?.name}</strong> and its scenarios, evidence files, graph, and approval records?</p>
        {deleteError && <Alert severity="error">{deleteError}</Alert>}
      </DialogContent>
      <DialogActions>
        <Button autoFocus disabled={deleteBusy} onClick={() => setDeleting(undefined)}>Cancel</Button>
        <Button color="error" variant="contained" disabled={deleteBusy} onClick={confirmDelete}>
          {deleteBusy ? 'Deleting…' : 'Delete workspace'}
        </Button>
      </DialogActions>
    </Dialog>
  </main>;
}

function Project({ workspace, routeStep, signOut, onRename }: {
  workspace: Workspace; routeStep: string; signOut: () => void; onRename: (name: string) => void;
}) {
  const [versions, setVersions] = useState<Version[]>([]);
  const [selectedVersion, selectVersion] = useState('');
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

  const open = (target: string) => go(target === 'hub' ? '/workspaces' : url(target));
  return <AppShell workspace={workspace} versions={versions} version={version} route={routeStep}
    go={open} select={selectVersion} fork={fork} forking={forking} signOut={signOut} onRename={onRename}>
    {error && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
    {version && routeStep === 'workflow' ? <Suspense fallback={<CircularProgress aria-label="Loading workflow" />}>
      <DagCanvasView open={open} workspaceId={workspace.id} versionId={version.id} />
    </Suspense> : routeStep === 'team' || routeStep === 'benchmarks' ? <GovernanceView workspace={workspace} route={routeStep} /> :
      version && (stepNumber >= 3 || routeStep === 'topology' || routeStep === 'diff') ?
        <AssessmentWorkspace workspace={workspace} version={version} versions={versions}
          step={routeStep === 'topology' ? 6 : routeStep === 'diff' ? 8 : stepNumber}
          view={routeStep === 'topology' || routeStep === 'diff' ? routeStep : undefined}
          key={version.id} /> :
      version ? <EvidenceWorkspace workspace={workspace} version={version} update={update}
        routeStep={routeStep} goToReview={() => open('step2')} openStep={open} readOnly={readOnly}
        key={version.id} /> : !error && <CircularProgress aria-label="Loading assessment" />}
  </AppShell>;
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
  const match = path.match(/^\/workspace\/([^/]+)\/(step[1-8]|workflow|topology|diff|team|benchmarks)$/);
  const workspace = workspaces.find((item) => item.id === match?.[1] && !item.deletionPending);
  const signOut = async () => {
    try { await request('/api/v1/auth/logout', { method: 'POST' }); setAnonymous(true); setWorkspaces(undefined); }
    catch (e) { setError(describeError(e)); }
  };
  return <div className="app-shell" data-theme="theme-spatial-glass">
    <a className="skip-link" href="#main">Skip to content</a>
    {!workspace && <header className="global-header">
      <div className="brand-mark"><Box size={17} /></div><span>Enterprise LLM Architect</span>
      <Button startIcon={<LogOut size={16} />} onClick={signOut}>Sign out</Button>
    </header>}
    {error && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
    {match && !workspace ? <main className="hub" id="main"><Alert severity="error">Workspace unavailable.</Alert>
      <Button onClick={() => go('/workspaces')}>Return to workspaces</Button></main> :
      workspace ? <Project key={workspace.id} workspace={workspace} routeStep={match![2]} signOut={signOut}
        onRename={(name) => setWorkspaces((items) => items?.map((item) => item.id === workspace.id ? { ...item, name } : item))} /> :
      <Hub workspaces={workspaces}
        onDeleted={(id) => setWorkspaces((items) => items?.filter((item) => item.id !== id))}
        onCleanupPending={(id) => setWorkspaces((items) => items?.map((item) =>
          item.id === id ? { ...item, deletionPending: true } : item))}
        created={(item) => {
        setWorkspaces([item, ...workspaces]); go(`/workspace/${item.id}/step1`);
      }} />}
  </div>;
}
