import { Button, Chip } from '@mui/material';

const STATUS: Record<string, string> = {
  queued: 'Queued', running: 'Extracting', retrying: 'Retrying', succeeded: 'Completed', failed: 'Failed',
  evidence_backed: 'Evidence-backed', user_overridden: 'User overridden', extracted: 'Extracted',
  pending_confirmation: 'Pending confirmation',
};

export function Status({ value }: { value: string }) {
  const labels: Record<string, string> = { evidence_backed: 'Evidence-Backed', user_overridden: 'User Override',
    extracted: 'Inferred', pending_confirmation: 'Pending Confirmation' };
  const tokens: Record<string, string> = { evidence_backed: 'verified', user_overridden: 'overridden',
    extracted: 'inferred', pending_confirmation: 'pending' };
  return <Chip className={tokens[value] ? undefined : `status status-${value}`}
    data-provenance={tokens[value]} label={labels[value] ?? STATUS[value] ?? value} size="small" />;
}

export function Pager({ offset, count, setOffset }: { offset: number; count: number; setOffset: (offset: number) => void }) {
  if (offset === 0 && count < 100) return null;
  return <div className="pager"><Button disabled={!offset} onClick={() => setOffset(offset - 100)}>Previous</Button>
    <span>Page {offset / 100 + 1}</span>
    <Button disabled={count < 100} onClick={() => setOffset(offset + 100)}>Next</Button></div>;
}
