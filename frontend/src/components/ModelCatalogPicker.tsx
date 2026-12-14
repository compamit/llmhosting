import { useEffect, useState } from 'react';
import { Alert, Button, Dialog, DialogContent, DialogTitle, TextField } from '@mui/material';
import { describeError, request } from '../api';
import type { Mode } from '../assessmentModel';

export type CatalogModel = { model_id: string; sku: string; provider: string; tier: string; license: string;
  context_tokens: number; parameters_b: number | null; region: string | null; billing_model: string; bf16_weight_gib: number | null;
  source_url: string; usd_input_per_million: number | null; usd_output_per_million: number | null;
  attention_layers: number | null; kv_heads: number | null; head_dimension: number | null;
  attention_type: 'mha' | 'gqa' | 'mla'; d_kv_latent: number | null; d_rope: number | null;
  usd_cache_read_per_million: number | null; usd_cache_write_per_million: number | null;
  processing_tier: string | null; serving_role: string;
  weight_access: string; commercial_terms: string; active_params_b: number | null;
  architecture_source: string | null;
  observed_on: string | null; price_source: string | null };

export function ModelCatalogPicker({ open, mode, onClose, onSelect, preferredTier }: {
  open: boolean; mode: Mode; onClose: () => void; onSelect: (model: CatalogModel) => void; preferredTier?: string | null;
}) {
  const [models, setModels] = useState<CatalogModel[]>([]);
  const [query, setQuery] = useState('');
  const [region, setRegion] = useState('');
  const [context, setContext] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setLoading(true); setError('');
    const timer = window.setTimeout(() => {
      const params = new URLSearchParams({ deployment_mode: mode, q: query.trim(), min_context: context || '1' });
      if (region.trim()) params.set('region', region.trim());
      void request<CatalogModel[]>(`/api/v1/catalog/models?${params}`, { signal: controller.signal }).then((items) => {
        if (!controller.signal.aborted) setModels(items);
      }, (e) => { if (!controller.signal.aborted) setError(describeError(e)); })
        .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    }, 150);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [open, mode, query, region, context]);

  return <Dialog open={open} onClose={onClose} fullWidth maxWidth="md">
    <DialogTitle>Model and hosting catalog</DialogTitle>
    <DialogContent>
      <div className="assessment-form">
        <TextField size="small" label="Search catalog" value={query} onChange={(e) => setQuery(e.target.value)} />
        <TextField size="small" label="Catalog region" value={region} onChange={(e) => setRegion(e.target.value)} />
        <TextField size="small" label="Minimum context" type="number" value={context} onChange={(e) => setContext(e.target.value)} />
      </div>
      {preferredTier && <p>Evidence suggests starting with the {preferredTier} tier.</p>}
      {error && <Alert severity="error">{error}</Alert>}
      {loading ? <p role="status">Loading models…</p> : <ul className="catalog-results">
        {[...models].sort((a, b) => Number(b.tier === preferredTier) - Number(a.tier === preferredTier)).map((model) =>
          <li key={model.sku} className="glass-panel panel-body">
            <strong>{model.model_id}</strong>
            <p>{model.provider} · {model.tier} · {model.serving_role.replaceAll('_', ' ')} · {model.license} · {model.context_tokens.toLocaleString()} tokens</p>
            <p>{model.weight_access.replaceAll('_', ' ')} · {model.commercial_terms.replaceAll('_', ' ')}
              {model.active_params_b != null && ` · ${model.active_params_b}B active parameters`}</p>
            <p>{model.region ?? 'Verify deployment region'} · {model.billing_model.replaceAll('-', ' ')}
              {model.bf16_weight_gib !== null && ` · ${model.bf16_weight_gib} GiB BF16 weights before runtime overhead`}</p>
            {model.usd_input_per_million !== null && model.usd_output_per_million !== null ?
              <p>${model.usd_input_per_million} input / ${model.usd_output_per_million} output per million tokens
                {model.observed_on && ` · ${model.observed_on}`}</p> : <p>Price requires a provider quote or planning rate.</p>}
            {model.usd_cache_read_per_million != null && <p>
              ${model.usd_cache_read_per_million} cache read
              {model.usd_cache_write_per_million != null && ` / $${model.usd_cache_write_per_million} cache write`}
              {' '}per million tokens{model.processing_tier && ` · ${model.processing_tier.replaceAll('_', ' ')}`}</p>}
            <Button component="a" href={model.source_url} target="_blank" rel="noreferrer">Model source</Button>
            {model.architecture_source && <Button component="a" href={model.architecture_source} target="_blank" rel="noreferrer">Architecture</Button>}
            {model.price_source && <Button component="a" href={model.price_source} target="_blank" rel="noreferrer">Provider details</Button>}
            <Button onClick={() => onSelect(model)}>Use {model.model_id}</Button>
          </li>)}
      </ul>}
      {!loading && !error && !models.length && <p>No catalog entries match these filters.</p>}
    </DialogContent>
  </Dialog>;
}
