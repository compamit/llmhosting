import { useState } from 'react';
import { Background, Controls, MarkerType, MiniMap, Position, ReactFlow } from '@xyflow/react';
import '@xyflow/react/dist/style.css';

export type ReviewGraphNode = { id: string; title: string; kind: string; status: string; source_ref_ids: string[] };
export type ReviewGraphEdge = { source: string; target: string; kind: string; source_ref_ids: string[] };
const palette: Record<string, string> = { Enterprise: '#a78bfa', Workload: '#67e8f9',
  AgenticWorkflow: '#67e8f9', VolumetricMetric: '#86efac', TimeBasis: '#fde68a', ComplianceRegime: '#fda4af' };

export default function KnowledgeGraphView({ nodes, edges, inspect, total }: {
  nodes: ReviewGraphNode[]; edges: ReviewGraphEdge[]; inspect: (references: string[]) => void; total?: number;
}) {
  const [focused, focus] = useState<string>();
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const neighbors = new Set([focused]);
  const group = new Map<string, string>();
  for (const edge of edges) {
    if (edge.source === focused) neighbors.add(edge.target);
    if (edge.target === focused) neighbors.add(edge.source);
    if (['HAS_OBSERVATION', 'SUGGESTED_OBSERVATION'].includes(edge.kind) && !group.has(edge.target)) group.set(edge.target, edge.source);
  }
  for (const edge of edges) {
    if (edge.kind === 'USES_TIME_BASIS' && !group.has(edge.target)) {
      const owner = group.get(edge.source);
      if (owner) group.set(edge.target, owner);
    }
  }
  const hubs = nodes.filter((node) => ['Workload', 'AgenticWorkflow'].includes(node.kind));
  const groups = new Map<string, ReviewGraphNode[]>(hubs.map((node) => [node.id, []]));
  groups.set('other', []);
  for (const node of nodes) {
    if (node.kind !== 'Enterprise' && !groups.has(node.id))
      (groups.get(group.get(node.id) ?? 'other') ?? groups.get('other')!).push(node);
  }
  const positions = new Map<string, { x: number; y: number }>();
  let offset = 0;
  for (const [hub, members] of groups) {
    const radius = 225 + Math.floor(Math.max(0, members.length - 1) / 12) * 140;
    const center = offset + radius;
    if (hub !== 'other') positions.set(hub, { x: center, y: radius });
    members.forEach((node, i) => {
      const ring = Math.floor(i / 12);
      const distance = 225 + ring * 140;
      const angle = 2 * Math.PI * (i % 12) / Math.min(12, members.length - ring * 12) - Math.PI / 2;
      positions.set(node.id, { x: center + distance * Math.cos(angle), y: radius + distance * Math.sin(angle) });
    });
    offset += 2 * radius + 300;
  }
  return <div>
    <div className="topology-actions">
      <span>{nodes.length} of {total ?? nodes.length} concepts</span>
      {Object.entries(palette).filter(([kind]) => nodes.some((node) => node.kind === kind))
        .map(([kind, color]) => <span style={{ color }} key={kind}>{kind.replace(/([a-z])([A-Z])/g, '$1 $2')}</span>)}
      {focused && <button type="button" onClick={() => focus(undefined)}>Show all connections</button>}
    </div>
    <div className="workflow-canvas" aria-label="Knowledge graph">
    <ReactFlow fitView minZoom={.1} colorMode="dark" nodesDraggable={false} onPaneClick={() => focus(undefined)}
      onNodeClick={(_, node) => {
        focus(node.id);
        inspect(byId.get(node.id)?.source_ref_ids ?? []);
      }}
      onEdgeClick={(_, edge) => {
        focus(edge.source);
        inspect((edge.data?.refs as string[] | undefined) ?? []);
      }}
      nodes={nodes.map((node) => ({
        id: node.id, position: positions.get(node.id) ?? { x: offset / 2, y: -145 },
        data: { label: <span title={node.id}>{node.title}<small style={{ display: 'block' }}>
          {node.kind} · {node.status.replaceAll('_', ' ')}
        </small></span> },
        sourcePosition: Position.Right, targetPosition: Position.Left, className: 'workflow-node',
        style: { borderColor: palette[node.kind] ?? '#7489a6', opacity: !focused || neighbors.has(node.id) ? 1 : .28 },
      }))}
      edges={edges.map((edge) => {
        const active = edge.source === focused || edge.target === focused;
        const color = palette[byId.get(edge.target)?.kind ?? ''] ?? '#7489a6';
        return { ...edge, id: `${edge.source}-${edge.kind}-${edge.target}`,
          data: { refs: edge.source_ref_ids },
          label: active ? edge.kind.replaceAll('_', ' ').toLowerCase() : undefined,
          style: { stroke: color, opacity: !focused || active ? .85 : .12 },
          markerEnd: active ? { type: MarkerType.ArrowClosed, color } : undefined };
      })}>
      <Background /><MiniMap pannable zoomable /><Controls />
    </ReactFlow>
    </div>
  </div>;
}
