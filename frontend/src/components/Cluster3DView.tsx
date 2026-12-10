import { Component, useState } from 'react';
import type { ReactNode } from 'react';
import { Canvas } from '@react-three/fiber';
import { Grid, OrbitControls } from '@react-three/drei';
import { Alert, Box, Button, Paper, Typography } from '@mui/material';
import { formatNumber } from '../assessmentModel';
import type { Mode, Result } from '../assessmentModel';

class SceneBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() { return this.state.failed ?
    <Alert severity="info">WebGL is unavailable. Use the component controls below to inspect the topology.</Alert> :
    this.props.children; }
}

export default function Cluster3DView({ result, mode }: { result: Result; mode: Mode }) {
  const [selected, select] = useState(0);
  const items = [
    { name: 'Ingress & routing', details: `${formatNumber(result.cases.at(-1)?.burst_calls_per_second, 3)} peak calls/s`, color: '#38bdf8' },
    { name: mode === 'managed_api' ? 'Managed model endpoint' : 'Inference GPU cluster',
      details: mode === 'managed_api' ? `${result.sizing.planned_replicas} capacity units` :
        `${result.sizing.total_gpus} GPUs · ${result.sizing.planned_replicas} replicas`, color: '#22d3ee' },
    ...result.components.map((item) => ({ name: item.name, details: `${item.quantity} ${item.unit}`, color: '#a78bfa' })),
  ];
  const visual = items.slice(0, 16);
  const center = visual.map((_, index): [number, number, number] => [(index % 4 - 1.5) * 2, 0, Math.floor(index / 4) * 2 - Math.floor((visual.length - 1) / 4)]);
  return <Paper variant="outlined" sx={{ p: 2, minWidth: 0 }}>
    <Typography component="h2" variant="h6">3D cluster topology</Typography>
    <Box sx={{ height: { xs: 320, md: 520 }, backgroundColor: 'var(--canvas)', borderRadius: 2 }}
      aria-label="Interactive isometric cluster model">
      <SceneBoundary><Canvas orthographic camera={{ position: [9, 8, 10], zoom: 45 }} dpr={[1, 1.5]}
        frameloop="demand" fallback={<Alert severity="info">WebGL is unavailable on this device.</Alert>}>
        <ambientLight intensity={1.8} /><directionalLight position={[3, 7, 4]} intensity={2.2} />
        <Grid args={[18, 18]} cellColor="#23334e" sectionColor="#37546e" />
        <OrbitControls makeDefault minZoom={22} maxZoom={100} maxPolarAngle={Math.PI / 2.1} />
        {visual.map((item, index) => <group key={index} position={center[index]}
          onClick={(event) => { event.stopPropagation(); select(index); }}>
          <mesh position={[0, .65, 0]}><boxGeometry args={[1.2, 1.3, 1.05]} />
            <meshStandardMaterial color={selected === index ? item.color : '#213448'} /></mesh>
          {[.25, .53, .81, 1.09].map((height) => <mesh key={height} position={[0, height, .54]}>
            <boxGeometry args={[1.02, .12, .07]} /><meshStandardMaterial color={item.color} emissive={item.color} emissiveIntensity={.3} />
          </mesh>)}
        </group>)}
      </Canvas></SceneBoundary>
    </Box>
    <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', py: 1 }}>
      {items.map((item, index) => <Button key={index} aria-pressed={selected === index}
        variant={selected === index ? 'contained' : 'outlined'} onClick={() => select(index)}>{item.name}</Button>)}
    </Box>
    {items.length > visual.length && <Typography variant="caption">First 16 components shown in the canvas.</Typography>}
    <Typography aria-live="polite">{items[selected]?.name} · {items[selected]?.details}</Typography>
  </Paper>;
}
