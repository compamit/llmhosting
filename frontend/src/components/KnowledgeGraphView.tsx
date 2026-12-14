import { useEffect, useMemo, useRef, useState } from 'react';
import { Maximize2, Minus, Plus, Search } from 'lucide-react';

export type ReviewGraphNode = { id: string; title: string; kind: string; status: string; source_ref_ids: string[] };
export type ReviewGraphEdge = { source: string; target: string; kind: string; source_ref_ids: string[] };
type Point = { x: number; y: number };
type Node = ReviewGraphNode & Point & { degree: number; radius: number; vx: number; vy: number };

const categories = [
  { title: 'Enterprise', color: '#22d3ee', kinds: ['Enterprise'] },
  { title: 'Workflows', color: '#48dca4', kinds: ['Workload', 'AgenticWorkflow'] },
  { title: 'Demand & time', color: '#fbc35e', kinds: ['VolumetricMetric', 'TimeBasis'] },
  { title: 'Systems', color: '#a5a1fc', kinds: ['SystemOfRecord', 'TechStack'] },
  { title: 'Policy & compliance', color: '#fb8299', kinds: ['ComplianceRegime', 'HostingPolicy'] },
  { title: 'Scope & objectives', color: '#70caff', kinds: ['CommercialScope', 'ServiceObjective'] },
];
const categoryColor = new Map(categories.flatMap(({ kinds, color }) => kinds.map((kind) => [kind, color])));
const colorFor = (kind: string) => categoryColor.get(kind) ?? '#9cb2c9';
const isHub = (kind: string) => ['Enterprise', 'Workload', 'AgenticWorkflow'].includes(kind);
const humanize = (kind: string) => kind.replaceAll('_', ' ').toLowerCase();
const previewTransform = { x: 0, y: 0, z: 1 };

function layout(nodes: ReviewGraphNode[], edges: ReviewGraphEdge[]) {
  const placed: Node[] = nodes.map((node, i) => {
    const angle = i * Math.PI * (3 - Math.sqrt(5));
    const distance = 13 * Math.sqrt(i + 1);
    return { ...node, x: distance * Math.cos(angle), y: distance * Math.sin(angle), degree: 0, radius: 0, vx: 0, vy: 0 };
  });
  const ids = new Map(placed.map((node) => [node.id, node]));
  const links = edges.flatMap((edge) => {
    const source = ids.get(edge.source), target = ids.get(edge.target);
    if (!source || !target || source === target) return [];
    source.degree++; target.degree++;
    return [{ edge, source, target }];
  });
  for (const node of placed) node.radius = (isHub(node.kind) ? 7 : 3.5) + Math.min(14, Math.sqrt(node.degree) * 2);
  const central = placed.find((node) => node.kind === 'Enterprise');
  const steps = placed.length > 350 ? 50 : 105;
  for (let tick = 0; tick < steps; tick++) {
    const cooling = 1 - .9 * tick / steps;
    for (let i = 0; i < placed.length; i++) {
      const a = placed[i];
      for (let j = i + 1; j < placed.length; j++) {
        const b = placed[j], dx = b.x - a.x, dy = b.y - a.y, distance = Math.max(1, Math.hypot(dx, dy));
        if (distance > 230) continue;
        const overlap = Math.max(0, a.radius + b.radius + 9 - distance);
        const force = (210 / distance ** 2 + overlap * .25) * cooling / distance;
        a.vx -= dx * force; a.vy -= dy * force; b.vx += dx * force; b.vy += dy * force;
      }
    }
    for (const { source: a, target: b } of links) {
      const dx = b.x - a.x, dy = b.y - a.y, distance = Math.max(1, Math.hypot(dx, dy));
      const span = (isHub(a.kind) && isHub(b.kind) ? 112 : 42) + a.radius + b.radius;
      const force = .045 * cooling * (distance - span) / distance;
      a.vx += dx * force; a.vy += dy * force; b.vx -= dx * force; b.vy -= dy * force;
    }
    for (const node of placed) {
      const gravity = node === central ? .15 : .009;
      node.vx = (node.vx - node.x * gravity) * .64;
      node.vy = (node.vy - node.y * gravity) * .64;
      node.x += node.vx; node.y += node.vy;
    }
  }
  return { placed, links, ids };
}

export default function KnowledgeGraphView({ nodes, edges, inspect, total }: {
  nodes: ReviewGraphNode[]; edges: ReviewGraphEdge[]; inspect: (references: string[]) => void; total?: number;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const pointer = useRef<{ start: Point; last: Point; moved: boolean } | null>(null);
  const [size, setSize] = useState({ x: 1, y: 1 });
  const [transform, setTransform] = useState(previewTransform);
  const [focused, focus] = useState('');
  const [hover, setHover] = useState('');
  const [query, setQuery] = useState('');
  const graph = useMemo(() => layout(nodes, edges), [nodes, edges]);
  const selection = graph.ids.get(focused);
  const incident = graph.links.filter(({ source, target }) => source.id === focused || target.id === focused);
  const term = query.trim().toLowerCase();
  const matching = nodes.filter((node) => !term || `${node.title} ${node.kind}`.toLowerCase().includes(term));
  const extent = graph.placed.reduce((current, node) => ({
    x: Math.max(current.x, Math.abs(node.x) + 55), y: Math.max(current.y, Math.abs(node.y) + 37),
  }), { x: 1, y: 1 });
  const scale = Math.min(2, size.x / (extent.x * 2), size.y / (extent.y * 2)) * transform.z;
  const screen = (point: Point): Point => ({
    x: size.x / 2 + transform.x + point.x * scale, y: size.y / 2 + transform.y + point.y * scale,
  });

  useEffect(() => {
    const element = canvas.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => setSize({ x: entry.contentRect.width, y: entry.contentRect.height }));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const element = canvas.current, ctx = element?.getContext('2d');
    if (!element || !ctx) return;
    const dpr = window.devicePixelRatio || 1;
    element.width = Math.round(size.x * dpr);
    element.height = Math.round(size.y * dpr);
    ctx.scale(dpr, dpr);
    const neighbors = new Set([focused, ...incident.flatMap(({ source, target }) => [source.id, target.id])]);
    for (const { edge, source, target } of graph.links) {
      const a = screen(source), b = screen(target);
      const active = source.id === focused || target.id === focused;
      ctx.globalAlpha = active ? .9 : focused ? .12 : .35;
      ctx.strokeStyle = colorFor(target.kind);
      ctx.lineWidth = active ? 1.8 : 1;
      ctx.setLineDash(edge.kind.startsWith('SUGGESTED') ? [4, 5] : []);
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
    }
    ctx.setLineDash([]);
    for (const node of graph.placed) {
      const match = !!term && `${node.title} ${node.kind}`.toLowerCase().includes(term);
      const emphasized = node.id === focused || node.id === hover || match;
      ctx.globalAlpha = emphasized || (!term && (!focused || neighbors.has(node.id))) ? 1 : .24;
      const point = screen(node), radius = Math.max(3, node.radius * scale);
      ctx.beginPath(); ctx.arc(point.x, point.y, radius, 0, 2 * Math.PI);
      ctx.fillStyle = colorFor(node.kind); ctx.fill();
      if (emphasized) { ctx.strokeStyle = '#effafe'; ctx.lineWidth = 2; ctx.stroke(); }
      if (emphasized || (isHub(node.kind) && (!focused || neighbors.has(node.id))) || transform.z > 2.2) {
        ctx.font = `${isHub(node.kind) ? 650 : 500} 12px Inter, sans-serif`;
        ctx.lineWidth = 4; ctx.strokeStyle = '#071827'; ctx.fillStyle = '#f3f9ff';
        const label = node.title.length > 44 ? `${node.title.slice(0, 43)}…` : node.title;
        ctx.strokeText(label, point.x + radius + 4, point.y + 4);
        ctx.fillText(label, point.x + radius + 4, point.y + 4);
      }
    }
  });

  const choose = (id: string) => {
    focus(id);
    const item = graph.ids.get(id);
    if (item) inspect(item.source_ref_ids);
  };
  const zoom = (factor: number) => setTransform((value) => ({ ...value, z: Math.min(5, Math.max(.45, value.z * factor)) }));
  const at = (el: HTMLCanvasElement, x: number, y: number) => {
    const rect = el.getBoundingClientRect();
    return { x: x - rect.left, y: y - rect.top };
  };
  const hit = (point: Point) => graph.placed.find((node) => {
    const target = screen(node);
    return Math.hypot(target.x - point.x, target.y - point.y) <= Math.max(8, node.radius * scale);
  });
  const edgeHit = (point: Point) => graph.links.reduce<{ edge: ReviewGraphEdge; distance: number } | undefined>(
    (best, { edge, source, target }) => {
      const a = screen(source), b = screen(target);
      const dx = b.x - a.x, dy = b.y - a.y;
      const projection = Math.max(0, Math.min(1, ((point.x - a.x) * dx + (point.y - a.y) * dy) / (dx * dx + dy * dy)));
      const distance = Math.hypot(point.x - a.x - projection * dx, point.y - a.y - projection * dy);
      return distance < (best?.distance ?? 6) ? { edge, distance } : best;
    }, undefined,
  )?.edge;

  if (!nodes.length) return <p>No graph concepts are available.</p>;
  return <section className="concept-graph" aria-label="Knowledge graph">
    <div className="concept-toolbar">
      <label><Search size={15} aria-hidden /><input type="search" value={query} placeholder="Find a concept"
        aria-label="Find a graph concept" onChange={(event) => setQuery(event.target.value)} /></label>
      <select value={selection && matching.some((node) => node.id === selection.id) ? selection.id : ''}
        aria-label="Inspect graph concept" onChange={(event) => choose(event.target.value)}>
        <option value=""> {matching.length ? 'Inspect a concept' : 'No matches'}</option>
        {matching.map((node) => <option key={node.id} value={node.id}>{node.title}</option>)}
      </select>
      <span>{nodes.length} of {total ?? nodes.length} concepts</span>
    </div>
    <div className="concept-viewport">
      <div className="concept-hud" aria-label="Graph view controls">
        <button type="button" aria-label="Zoom in" onClick={() => zoom(1.3)}><Plus size={16} /></button>
        <button type="button" aria-label="Zoom out" onClick={() => zoom(1 / 1.3)}><Minus size={16} /></button>
        <button type="button" aria-label="Reset graph view" onClick={() => { setTransform(previewTransform); focus(''); }}><Maximize2 size={16} /></button>
      </div>
      <canvas ref={canvas} aria-hidden="true"
        onPointerDown={(event) => {
          const point = at(event.currentTarget, event.clientX, event.clientY);
          pointer.current = { start: point, last: point, moved: false };
          event.currentTarget.setPointerCapture(event.pointerId);
        }}
        onPointerMove={(event) => {
          const point = at(event.currentTarget, event.clientX, event.clientY), drag = pointer.current;
          if (!drag) { setHover(hit(point)?.id ?? ''); return; }
          if (!drag.moved && Math.hypot(point.x - drag.start.x, point.y - drag.start.y) < 4) return;
          drag.moved = true;
          const dx = point.x - drag.last.x, dy = point.y - drag.last.y;
          setTransform((value) => ({ ...value, x: value.x + dx, y: value.y + dy }));
          drag.last = point;
        }}
        onPointerUp={(event) => {
          const drag = pointer.current; pointer.current = null;
          if (!drag || drag.moved) return;
          const point = at(event.currentTarget, event.clientX, event.clientY), node = hit(point);
          if (node) { choose(node.id); return; }
          const edge = edgeHit(point);
          if (edge) { focus(edge.source); inspect(edge.source_ref_ids); } else focus('');
        }}
        onPointerCancel={() => { pointer.current = null; }}
        onPointerLeave={() => setHover('')}
      />
    </div>
    <div className="concept-legend">{categories.filter(({ kinds }) => nodes.some((node) => kinds.includes(node.kind)))
      .map(({ title, color }) => <span key={title}><i style={{ background: color }} aria-hidden />{title}</span>)}
      <span><i className="suggested-key" aria-hidden />Suggested relationship</span>
    </div>
    {selection && <div className="concept-selection"><strong>{selection.title}</strong>
      <span>{selection.kind} · {humanize(selection.status)}</span>
      {selection.source_ref_ids.length > 0 && <button type="button" onClick={() => inspect(selection.source_ref_ids)}>Inspect concept citation</button>}
      {incident.map(({ edge, source, target }) => <button type="button" key={`${edge.source}-${edge.kind}-${edge.target}`}
        onClick={() => inspect(edge.source_ref_ids)} disabled={!edge.source_ref_ids.length}>
        {source.title} · {humanize(edge.kind)} · {target.title}
      </button>)}
    </div>}
  </section>;
}
