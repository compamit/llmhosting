export interface Workspace {
  deletionPending: boolean;
  id: string;
  name: string;
  desiredSolution: string;
  role: 'admin' | 'contributor' | 'reader';
  latestVersionId: string;
}

export interface MaterialValue {
  value: unknown;
  revision: number;
  status: string;
  rationale?: string;
}

export interface Version {
  id: string;
  versionLabel: string;
  parentVersionId: string | null;
  currentStep: number;
  dagState: {
    step1?: { desired_solution?: MaterialValue };
    step2?: { reviews?: Record<string, MaterialValue> };
  };
}

export interface Artifact {
  id: string;
  file_name: string;
  mime_type: string;
  processing_status: string;
  job_id: string | null;
  triage?: { classified_units: number; high_signal_units: number; table_blocks: number; cover_units_skipped?: number } | null;
}

export interface EvidenceReference {
  id: string;
  locator: Record<string, unknown>;
  extracted_quote: string | null;
  extracted_claim: {
    kind: string; value?: unknown; status?: string; preview_id?: string; confidence?: number;
    context?: Record<string, string>; ocr_status?: string; vision_status?: string;
    interpretation?: { category: string; summary: string; observations: string[] };
  };
}

export class ApiError extends Error {
  constructor(message: string, readonly code?: string) { super(message); }
}

let refreshing: Promise<boolean> | undefined;

function refresh(): Promise<boolean> {
  refreshing ??= fetch('/api/v1/auth/refresh', { method: 'POST' })
    .then((response) => response.ok, () => false)
    .finally(() => { refreshing = undefined; });
  return refreshing;
}

export async function request<T>(path: string, init?: RequestInit, retry = true): Promise<T> {
  const response = await fetch(path, init);
  if (response.status === 401 && retry && !path.startsWith('/api/v1/auth/')) {
    if (await refresh()) return request(path, init, false);
  }
  if (response.status === 204) return undefined as T;
  const body = await response.json();
  if (!response.ok) {
    const detail = typeof body.detail === 'string' ? body.detail : body.detail?.message ?? body.detail?.[0]?.msg;
    throw new ApiError(detail ?? 'Request failed', response.status === 401 ? 'UNAUTHENTICATED' : String(response.status));
  }
  return body as T;
}

export function jsonPost(value: unknown): RequestInit {
  return { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) };
}

export async function gql<T>(query: string, variables: Record<string, unknown> = {}, retry = true): Promise<T> {
  const result = await request<{ data: T; errors?: { message: string; extensions?: { code: string } }[] }>(
    '/graphql', jsonPost({ query, variables }),
  );
  const error = result.errors?.[0];
  if (error) {
    if (retry && error.extensions?.code === 'UNAUTHENTICATED' && await refresh()) {
      return gql(query, variables, false);
    }
    throw new ApiError(error.message, error.extensions?.code);
  }
  return result.data;
}

export const workspaceFields = 'id name desiredSolution role latestVersionId deletionPending';
export const versionFields = 'id versionLabel parentVersionId currentStep dagState';
export const artifactPath = (workspace: string) => `/api/v1/workspaces/${workspace}/artifacts`;
export const describeError = (error: unknown) => error instanceof Error ? error.message : 'Request failed';
