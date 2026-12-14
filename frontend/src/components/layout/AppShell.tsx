import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { Box, Button, Chip, Drawer, IconButton, Menu, MenuItem, TextField } from '@mui/material';
import { Bell, Box as Cube, ChartNoAxesCombined, GitFork, LayoutGrid, Menu as MenuIcon, Pencil, Workflow } from 'lucide-react';
import { artifactPath, describeError, gql, request } from '../../api';
import type { Artifact, Version, Workspace } from '../../api';
import type { Assessment, Readiness } from '../../assessmentModel';
import { PlinthStepper } from './PlinthStepper';

export const steps = ['Solution Intake & Evidence', 'Evidence & Citations', 'Workload & Demand',
  'Constraints & SLOs', 'Model Stack & Routing', 'Pipeline & Infra Sizing',
  'Load & Failure Simulation', 'Lifecycle TCO & Approval'];

export function AppShell({ workspace, versions, version, route, go, select, fork, forking, signOut, onRename, children }: {
  workspace: Workspace; versions: Version[]; version?: Version; route: string;
  go: (target: string) => void; select: (id: string) => void; fork: () => void;
  forking: boolean; signOut: () => void; onRename: (name: string) => void; children: ReactNode;
}) {
  const [collapsed, collapse] = useState(false);
  const [name, setName] = useState(workspace.name);
  const [editing, edit] = useState(false);
  const [error, setError] = useState('');
  const [jobsOpen, showJobs] = useState(false);
  const [jobs, setJobs] = useState<Artifact[]>([]);
  const [profile, setProfile] = useState<HTMLElement | null>(null);
  const [gates, setGates] = useState<number | null>(null);
  const [estimateCurrent, setEstimateCurrent] = useState(false);
  const [failureValidated, setFailureValidated] = useState(false);
  const reader = workspace.role === 'reader';
  const active = jobs.filter((job) => ['queued', 'running', 'retrying'].includes(job.processing_status)).length;
  const recordedStages = [!!Object.keys(version?.dagState.step2?.reviews ?? {}).length,
    estimateCurrent, estimateCurrent, estimateCurrent, estimateCurrent, failureValidated, gates === 4];
  useEffect(() => {
    let mounted = true;
    async function load() {
      try {
        const result = await request<Artifact[]>(artifactPath(workspace.id));
        if (mounted) setJobs(result);
      } catch (e) { if (mounted && jobsOpen) setError(describeError(e)); }
    }
    void load();
    const timer = window.setInterval(load, jobsOpen ? 3000 : 15000);
    return () => { mounted = false; clearInterval(timer); };
  }, [workspace.id, jobsOpen]);
  useEffect(() => {
    setGates(null); setEstimateCurrent(false); setFailureValidated(false);
  }, [version?.id]);
  useEffect(() => {
    let mounted = true;
    const applyReadiness = (readiness: Readiness) => {
      setGates(Object.values(readiness.gates).filter(Boolean).length);
      setFailureValidated(!!readiness.gates.compatible_benchmark && !!readiness.gates.failure_capacity);
    };
    const refresh = () => {
      if (!version) return;
      request<Assessment>(
        `/api/v1/workspaces/${workspace.id}/versions/${version.id}/assessment`,
      ).then((result) => {
        if (!mounted) return;
        const current = !!result.plan && !result.plan.stale;
        setEstimateCurrent(current);
        if (result.approval) applyReadiness(result.approval.checklist);
        else if (!current) { setGates(null); setFailureValidated(false); }
      }, () => {});
    };
    const update = (event: Event) => {
      const detail = (event as CustomEvent<{ version: string; readiness: Readiness }>).detail;
      if (detail?.version === version?.id) applyReadiness(detail.readiness);
    };
    refresh();
    window.addEventListener('assessment-readiness', update);
    window.addEventListener('assessment-saved', refresh);
    return () => {
      mounted = false;
      window.removeEventListener('assessment-readiness', update);
      window.removeEventListener('assessment-saved', refresh);
    };
  }, [workspace.id, version?.id, route]);

  async function rename() {
    try {
      const result = await gql<{ renameWorkspace: string }>(
        'mutation($w:UUID!,$n:String!){renameWorkspace(workspaceId:$w,name:$n)}',
        { w: workspace.id, n: name },
      );
      onRename(result.renameWorkspace); edit(false); setError('');
    } catch (e) { setError(describeError(e)); }
  }
  const nav = (id: string, label: string, icon: ReactNode, done?: boolean) =>
    <button key={label} title={label} aria-label={label} aria-current={route === id && label !== 'Export Proposal' ? 'page' : undefined}
      className={route === id ? 'active' : ''} onClick={() => go(id)}>
      {icon}<span>{label}</span>{done && <i className="stage-complete" aria-label="Progress recorded" />}
    </button>;

  return <Box className={`project ${collapsed ? 'collapsed' : ''}`}>
    <Box component="header" className="project-bar">
      <IconButton aria-label={collapsed ? 'Expand assessment navigation' : 'Collapse assessment navigation'}
        onClick={() => collapse(!collapsed)}><MenuIcon size={19} /></IconButton>
      {editing ? <form className="inline-name" onSubmit={(e) => { e.preventDefault(); void rename(); }}>
        <TextField size="small" label="Workspace name" autoFocus value={name} onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Escape') edit(false); }} />
        <Button type="submit">Save</Button>
      </form> : <><strong className="project-name" title={workspace.name}>{workspace.name}</strong>
        {!reader && <IconButton aria-label="Rename workspace" onClick={() => { setName(workspace.name); edit(true); }}><Pencil size={15} /></IconButton>}</>}
      <div className="project-tools">
        <select aria-label="Scenario version" value={version?.id ?? ''} onChange={(e) => select(e.target.value)}>
          {versions.map((item) => <option key={item.id} value={item.id}>{item.versionLabel}</option>)}
        </select>
        {!reader && <Button variant="outlined" size="small" startIcon={<GitFork size={15} />}
          disabled={!version || forking} onClick={fork}>Fork scenario</Button>}
      </div>
      <div className="view-switch" role="group" aria-label="Workspace view">
        <Button aria-pressed={route === 'workflow'} startIcon={<Workflow size={15} />} onClick={() => go('workflow')}>2D Workflow DAG</Button>
        <Button aria-pressed={route === 'topology'} startIcon={<Cube size={15} />} onClick={() => go('topology')}>3D Topology</Button>
        <Button aria-pressed={route === 'diff'} startIcon={<ChartNoAxesCombined size={15} />} onClick={() => go('diff')}>Scenario Diff</Button>
      </div>
      <Chip clickable onClick={() => go('step8')} label={gates === null ? 'Readiness' : `${gates}/4 Gates`} />
      <IconButton aria-label={`Background jobs, ${active} active`} onClick={() => showJobs(true)}><Bell size={18} /></IconButton>
      <Chip clickable label={workspace.role} aria-label="User profile" onClick={(e) => setProfile(e.currentTarget)} />
      <Menu anchorEl={profile} open={!!profile} onClose={() => setProfile(null)}>
        <MenuItem onClick={() => { setProfile(null); go('team'); }}>Team RBAC</MenuItem>
        <MenuItem onClick={signOut}>Sign out</MenuItem>
      </Menu>
    </Box>
    <aside className="side-nav"><nav aria-label="Assessment workflow">
      <p>Workspace</p>
      {nav('hub', 'Hub', <LayoutGrid size={17} />)}
      {nav('step1', '1. Solution Intake & Evidence', <b className="step-index">1</b>, !!version)}
      <p>Assessment Workflow</p>
      {steps.slice(1).map((label, i) => {
        const stage = i + 2;
        return nav(`step${stage}`, `${stage}. ${label}`, <b className="step-index">{stage}</b>, recordedStages[i]);
      })}
      <p>Compare &amp; Govern</p>
      {nav('diff', 'Scenario Diff', <ChartNoAxesCombined size={17} />)}
      {nav('benchmarks', 'Benchmarks & Pricing', <b className="step-index">↗</b>)}
      {nav('team', 'Team RBAC', <b className="step-index">◎</b>)}
      {nav('step8', 'Export Proposal', <b className="step-index">↓</b>)}
    </nav></aside>
    <main className="project-main" id="main">
      <PlinthStepper route={route} go={go} />
      {error && <p role="alert">{error}</p>}{children}
    </main>
    <Drawer anchor="right" open={jobsOpen} onClose={() => showJobs(false)}
      slotProps={{ paper: { sx: { width: 'min(420px, 100vw)', p: 3, bgcolor: 'var(--chrome)',
        backdropFilter: 'var(--glass-blur)' } } }}>
      <h2>Background jobs</h2>
      {jobs.length ? <ul>{jobs.map((job) => <li key={job.id}>
        {job.file_name} · {job.processing_status}
      </li>)}</ul> : <p>No evidence jobs recorded.</p>}
      <Button onClick={() => showJobs(false)}>Close</Button>
    </Drawer>
  </Box>;
}
