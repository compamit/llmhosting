import { useState } from 'react';
import { Box, Button, IconButton, Popover, Tooltip, Typography } from '@mui/material';
import { Info } from 'lucide-react';

const guides: Record<string, [string, string]> = {
  active_users: ['How many people use the tool during the chosen time.', 'More active users can mean more requests at once.'],
  interval_seconds: ['How long you watched the workload, in seconds.', 'The same work in less time needs more capacity.'],
  turns_per_user: ['How many requests each person sends in that time.', 'More requests can raise compute and token charges.'],
  observed_work_units: ['How many documents, calls, or transactions you counted.', 'A direct volume can size work even when user headcount is unknown.'],
  turns_per_work_unit: ['How often your app starts a turn for each item counted.', 'A larger value increases traffic and usage charges.'],
  'Concurrent sequence slots per replica': ['How many requests one model copy can keep active.', 'Fewer slots can require more replicas even if token throughput is high.'],
  calls_per_turn: ['How often the app calls a model for one user request.', 'Extra model calls increase traffic and cost.'],
  cache_hit_rate: ['The share of requests answered from saved results.', 'A higher hit rate can reduce model calls.'],
  service_seconds: ['How long one model call usually takes.', 'Slower calls keep servers busy for longer.'],
  burst_multiplier: ['How much busier rush hour is than an average moment.', 'A higher rush multiplier can require more capacity.'],
  system_tokens: ['Words and symbols in the instructions sent with each request.', 'Longer instructions add input cost and memory.'],
  user_tokens: ['Words and symbols in a typical user request.', 'More input can increase latency, memory, and token cost.'],
  tool_tokens: ['Words and symbols used to describe tools and their arguments.', 'Longer tool definitions add input tokens to each call.'],
  history_tokens: ['Previous conversation text sent back to the model.', 'More history increases input cost and memory.'],
  retrieval_tokens: ['How much text the app adds from search results.', 'More retrieved text takes more memory and costs more to read.'],
  generation_tokens: ['Room reserved for the model’s answer.', 'Longer answers use more compute and can cost more.'],
  model_context: ['How much text the model can handle in one request and answer.', 'Long contexts can require more GPU memory.'],
  ttft_slo_ms: ['How quickly the answer should begin in a busy case.', 'Faster targets may need more parallel capacity.'],
  tpot_slo_ms: ['How quickly each piece of the answer should arrive once it starts.', 'A tighter target limits how much work a GPU can serve at once.'],
  replicas_per_failure_domain: ['How many serving copies stop together during the planned outage.', 'A larger outage needs more spare capacity.'],
  task_success_rate: ['The share of requests that finish successfully.', 'More failed requests raise the cost per successful task.'],
  estimated_calls_per_replica_second: ['How many model calls one serving copy can finish per second.', 'Lower throughput requires more copies. Confirm with a load test.'],
  failover_replicas: ['Extra model copies available when others stop.', 'Extra copies add resilience and running cost.'],
  active_hours_per_month: ['How many hours per month the workload is active.', 'More active hours increase total token or compute charges.'],
  parameters_b: ['How many billions of weights the model has.', 'More weights usually need more GPU memory.'],
  weight_bits: ['How many bits are used to store each model weight.', 'Lower precision saves memory and needs quality testing.'],
  gpu_memory_gib: ['How much memory is on one GPU.', 'More memory per GPU can reduce the number needed per copy.'],
  kv_bytes_per_token: ['How much GPU memory one live token adds.', 'A larger cache leaves less room for simultaneous requests.'],
  runtime_gib: ['GPU memory used by the serving software.', 'This memory must fit alongside the weights and live requests.'],
  headroom_fraction: ['The share of GPU memory kept free.', 'More spare room can make serving steadier and require more GPUs.'],
  cpu_seconds_per_call: ['CPU time used to prepare and finish one model request.', 'More CPU work can raise host costs.'],
  ram_gib_per_replica: ['Host memory needed for one model copy.', 'Larger RAM allocations can increase server costs.'],
  gpu_billed_hours_per_month: ['How many hours the GPUs are billed each month.', 'More billed hours increase the GPU bill.'],
  month_one_adoption: ['The share of eventual usage expected in month one.', 'Lower early adoption can reduce early usage costs.'],
  ramp_months: ['How many months usage takes to reach the planned level.', 'A longer ramp can delay spending.'],
  one_time_usd: ['Upfront deployment and setup costs.', 'This changes total ownership cost.'],
  runtime: ['The software that serves the model.', 'Runtime support and speed affect GPU count and operating cost.'],
  precision: ['How much detail is used to store model weights.', 'Smaller weights can fit on fewer GPUs. Check quality before changing precision.'],
  model_id: ['The specific model and version you plan to run.', 'Different versions have different prices, sizes, and quality.'],
  sku: ['The hardware or service configuration you pay for.', 'A larger configuration typically costs more per hour.'],
  region: ['Where the model and data are processed.', 'Available machines and prices vary by location.'],
  provider: ['Who operates the platform or sells the service.', 'Providers have different fees, quotas, and service terms.'],
  'Benchmark import': ['Results measured under normal traffic and failure conditions.', 'These results show whether the plan needs spare capacity.'],
  'Price snapshot': ['A dated record of the rate charged for this deployment.', 'An expired or mismatched price cannot support approval.'],
  'Operational owner': ['The person responsible for keeping the service running.', 'Ownership establishes who responds during failures.'],
};

export function FieldInfoPopover({ fieldKey, label, onApplyDefault }: {
  fieldKey: string; label: string; onApplyDefault?: () => void;
}) {
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  const [meaning, impact] = guides[fieldKey] ?? [`The planned value for ${label.toLowerCase()}.`,
    'Use a measured value or a supplier quote to make the estimate more accurate.'];
  return <>
    <Tooltip disableHoverListener={!!anchor} disableFocusListener={!!anchor} title={anchor ? '' : <>
      <Typography variant="body2">{meaning}</Typography>
      <Typography variant="body2">{impact}</Typography>
      {onApplyDefault && <Button color="inherit" size="small" type="button" onClick={onApplyDefault}>Fill typical value</Button>}
    </>}><IconButton size="small" aria-label={`Explain ${label}`}
      onClick={(event) => setAnchor(event.currentTarget)}><Info size={16} /></IconButton></Tooltip>
    <Popover open={!!anchor} anchorEl={anchor} onClose={() => setAnchor(null)}
      slotProps={{ paper: { role: 'dialog', 'aria-label': label } }}
      anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}>
      <Box sx={{ p: 2, maxWidth: 300 }}>
        <Typography fontWeight={700}>{label}</Typography>
        <Typography variant="body2">{meaning}</Typography>
        <Typography variant="body2">{impact}</Typography>
        {onApplyDefault && <Button type="button" onClick={() => { onApplyDefault(); setAnchor(null); }}>
          Fill typical value
        </Button>}
      </Box>
    </Popover>
  </>;
}
