import { useState } from 'react';
import { Background, Controls, MiniMap, ReactFlow, MarkerType } from '@xyflow/react';
import type { Edge, Node } from '@xyflow/react';
import { Button, Drawer } from '@mui/material';
import { steps } from './layout/AppShell';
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
  draggable: false, connectable: false, className: 'workflow-node' })) as Node[];

export default function DagCanvasView({ open }: { open: (route: string) => void }) {
  const [selected, select] = useState<string | null>(null);
  const number = selected?.startsWith('step') ? Number(selected.slice(4)) : 5;
  return <section>
    <div className="page-heading"><div><h1>Assessment workflow</h1><p>Select a stage or deployment track to inspect it.</p></div></div>
    <div className="workflow-canvas">
      <ReactFlow colorMode="dark" nodes={positioned} edges={edges} fitView minZoom={.18} maxZoom={1.8}
        nodesDraggable={false} nodesConnectable={false} onNodeClick={(_, node) => select(node.id)}
        onSelectionChange={({ nodes: selection }) => { if (selection[0]) select(selection[0].id); }}>
        <Background /><MiniMap pannable zoomable /><Controls />
      </ReactFlow>
    </div>
    <Drawer open={!!selected} anchor="right" onClose={() => select(null)}
      slotProps={{ paper: { sx: { width: 'min(410px, 100vw)', p: 3, bgcolor: 'var(--chrome)',
        backdropFilter: 'var(--glass-blur)' } } }}>
      <h2>{selected?.startsWith('track') ? nodes.find((node) => node.id === selected)?.data.label as string : steps[number - 1]}</h2>
      <p>{details[number - 1]}</p>
      <Button onClick={() => { select(null); open(`step${number}`); }}>Open {steps[number - 1]}</Button>
      <Button onClick={() => select(null)}>Close</Button>
    </Drawer>
  </section>;
}
