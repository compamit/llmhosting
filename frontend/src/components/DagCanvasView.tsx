import { useEffect, useState } from 'react';
import { Background, Controls, MiniMap, ReactFlow, MarkerType, PanOnScrollMode } from '@xyflow/react';
import type { Edge, Node } from '@xyflow/react';
import { Button, Drawer } from '@mui/material';
import { steps } from './layout/AppShell';
import { request } from '../api';
import { currency, labels } from '../assessmentModel';
import type { Assessment } from '../assessmentModel';
import LineageDetails from './LineageDetails';
import type { Lineage } from './LineageDetails';
import '@xyflow/react/dist/style.css';

const details = ['Describe the solution and upload supporting documents.',
  'Review source excerpts and confirm or override claims.',
  'Use cited evidence to estimate workload and concurrency.',
  'Record placement restrictions and latency objectives.',
  'Select a model, serving runtime, and deployment track.',
  'Size the complete pipeline and review its topology.',
  'Validate measured burst and failover capacity.',
  'Compare lifecycle costs, export, and review readiness gates.'];
const nodes: Node[] = [
  ...steps.map((label, i) => ({ id: `step${i + 1}`,
    data: { label: `${i + 1}. ${label}` },
    position: { x: [0, 280, 560, 840, 1120, 1720, 2000, 2280][i], y: 120 } })),
  ...['Managed model API', 'Managed / serverless GPU', 'Self-managed / edge'].map((label, i) =>
    ({ id: `track${i}`, data: { label }, position: { x: 1415, y: i * 120 } })),
];
const edge = (source: string, target: string, label?: string): Edge => ({
  id: `${source}-${target}`, source, target, type: 'smoothstep',
  markerEnd: { type: MarkerType.ArrowClosed, color: label ? '#a78bfa' : '#67e8f9' },
  style: label ? { strokeDasharray: '7 5', stroke: '#a78bfa' } : { stroke: '#67e8f9' },
  label, labelStyle: { fill: '#ddd6fe' }, labelBgStyle: { fill: '#0f172a' },
});
const edges = [
  ...[1, 2, 3, 4, 6, 7].map((i) => edge(`step${i}`, `step${i + 1}`)),
  ...[0, 1, 2].flatMap((i) => [edge('step5', `track${i}`), edge(`track${i}`, 'step6')]),
  edge('step7', 'step3', 'Recalibrate demand'), edge('step7', 'step6', 'Revise sizing'),
  edge('step8', 'step5', 'Revisit routing'),
];
const positioned = nodes.map((node) => ({ ...node, sourcePosition: 'right', targetPosition: 'left',
  draggable: false, connectable: false, selectable: false, className: 'workflow-node workflow-step-node' })) as Node[];

export default function DagCanvasView({ open, workspaceId, versionId }: {
  open: (route: string) => void; workspaceId: string; versionId: string;
}) {
  const [selected, select] = useState<string | null>(null);
  const [record, setRecord] = useState<Assessment>();
  const [concepts, setConcepts] = useState<number>();
  const [trail, setTrail] = useState<Lineage | null>();
  const [showDependencies, setShowDependencies] = useState(false);
  const number = selected?.startsWith('step') ? Number(selected.slice(4)) : 5;
  useEffect(() => {
    const controller = new AbortController();
    const base = `/api/v1/workspaces/${workspaceId}/versions/${versionId}`;
    async function load() {
      const [assessment, knowledge, lineage] = await Promise.allSettled([
        request<Assessment>(`${base}/assessment`, { signal: controller.signal }),
        request<{ knowledge?: { concept_count: number } }>(`${base}/knowledge`, { signal: controller.signal }),
        request<Lineage | null>(`${base}/cost-lineage`, { signal: controller.signal }),
      ]);
      if (!controller.signal.aborted) {
        if (assessment.status === 'fulfilled') setRecord(assessment.value);
        if (knowledge.status === 'fulfilled') setConcepts(knowledge.value.knowledge?.concept_count);
        if (lineage.status === 'fulfilled') setTrail(lineage.value);
      }
    }
    void load();
    const timer = window.setInterval(load, 6000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [workspaceId, versionId]);
  const plan = record?.plan;
  const result = record?.approval?.checklist.priced_result ?? plan?.result;
  const peak = result?.cases.find((item) => item.name === 'peak');
  const expected = result?.cases.find((item) => item.name === 'expected');
  const gates = record?.approval?.checklist.gates;
  const summaries = [
    record?.label, concepts === undefined ? undefined : `${concepts} evidence concepts`,
    peak && `${peak.burst_calls_per_second.toFixed(2)} peak calls/s`,
    plan && `${plan.inputs.ttft_slo_ms} ms response-start target`,
    plan && labels[plan.inputs.mode],
    result && `${result.sizing.planned_replicas} planned serving units`,
    gates ? `${Object.values(gates).filter(Boolean).length}/4 gates` : undefined,
    expected && currency(expected.monthly_usd),
  ];
  const displayed = positioned.map((node, index) => ({
    ...node,
    data: { label: <button type="button" className="workflow-step-button nodrag nopan"
      onClick={() => select(node.id)}>
      <strong>{node.data.label as string}</strong>
      {index < steps.length && summaries[index] && <span>{summaries[index]}</span>}
    </button> },
  }));
  const displayedEdges = showDependencies && trail ? trail.links.map((link) => ({
    ...edge(link.source, link.target, link.label), style: { stroke: '#67e8f9' },
  })) : edges;
  return <section>
    <div className="page-heading"><div><h1>Cost lineage</h1><p>Trace the saved workload, infrastructure, and cost assumptions.</p></div></div>
    {trail && <Button aria-pressed={showDependencies} onClick={() => setShowDependencies(!showDependencies)}>
      Show saved calculation links
    </Button>}
    <div className="workflow-canvas">
      <ReactFlow colorMode="dark" nodes={displayed} edges={displayedEdges} fitView minZoom={.18} maxZoom={1.8}
        panOnScroll panOnScrollMode={PanOnScrollMode.Horizontal} zoomOnScroll={false}
        nodesDraggable={false} nodesConnectable={false} nodesFocusable={false}>
        <Background /><MiniMap pannable zoomable /><Controls />
      </ReactFlow>
    </div>
    <Drawer open={!!selected} anchor="right" onClose={() => select(null)}
      slotProps={{ paper: { sx: { width: 'min(410px, 100vw)', p: 3, bgcolor: 'var(--chrome)',
        backdropFilter: 'var(--glass-blur)' } } }}>
      <h2>{selected?.startsWith('track') ? nodes.find((node) => node.id === selected)?.data.label as string : steps[number - 1]}</h2>
      <p>{details[number - 1]}</p>
      {trail && <LineageDetails trail={trail} step={number} workspace={workspaceId} />}
      <Button onClick={() => { select(null); open(`step${number}`); }}>Open {steps[number - 1]}</Button>
      <Button onClick={() => select(null)}>Close</Button>
    </Drawer>
  </section>;
}
