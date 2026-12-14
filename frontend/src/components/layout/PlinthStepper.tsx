import { Activity, ArrowRight, ChartNoAxesCombined, ClipboardList, Cpu, Network } from 'lucide-react';

const stages = [
  { title: 'Intake & evidence', icon: ClipboardList, steps: [1, 2], color: 'cyan' },
  { title: 'Demand & service levels', icon: Network, steps: [3, 4], color: 'emerald' },
  { title: 'Models & GPU sizing', icon: Cpu, steps: [5, 6], color: 'amber' },
  { title: 'Benchmark & resilience', icon: Activity, steps: [7], color: 'cyan' },
  { title: 'Cost & approval', icon: ChartNoAxesCombined, steps: [8], color: 'amber' },
];

export function PlinthStepper({ route, go }: { route: string; go: (route: string) => void }) {
  const activeStep = Number(route.match(/^step(\d)$/)?.[1]) ||
    ({ workflow: 1, topology: 6, benchmarks: 7, diff: 8 } as Record<string, number>)[route];
  if (!activeStep) return null;
  return <nav className="plinth-stepper" aria-label="Right-sizing stages">
    {stages.map(({ title, icon: Icon, steps, color }) => {
      const current = steps.includes(activeStep);
      return <button type="button" key={title} data-tone={color} aria-current={current ? 'step' : undefined}
        onClick={() => go(`step${steps[0]}`)}>
        <span className="plinth-icon"><Icon size={20} aria-hidden /></span>
        <span>{title}</span><ArrowRight size={14} className="plinth-arrow" aria-hidden />
      </button>;
    })}
  </nav>;
}
