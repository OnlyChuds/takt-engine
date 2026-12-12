import type {
  CaseDetail,
  CaseSummary,
  DashboardData,
  ExecutiveBrief,
  FilePreviewData,
  PolicyItem,
  SearchHit,
  SseEvent,
  WorkbookSheet,
  WorkspaceConfig,
} from "./types";

export const API_BASE = (process.env.NEXT_PUBLIC_API_URL || "").replace(
  /\/$/,
  ""
);

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {};
  if (init?.body !== undefined && init?.body !== null) {
    headers["Content-Type"] = "application/json";
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      ...headers,
      ...(init?.headers || {}),
    },
    cache: "no-store",
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      if (err?.detail) detail = String(err.detail);
    } catch {
      // ignore non-json error bodies
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export function rawFileUrl(filePath: string): string {
  return `${API_BASE}/api/files/raw?path=${encodeURIComponent(filePath)}`;
}

export function caseDocumentUrl(id: number, inline = false): string {
  return `${API_BASE}/api/case-documents/${id}${inline ? "?inline=true" : ""}`;
}

export function fetchWorkbook(id: number, signal: AbortSignal) {
  return apiFetch<WorkbookSheet[]>(`/api/case-documents/${id}/sheets`, { signal });
}

export function fetchFilePreview(
  filePath: string,
  locator?: string
): Promise<FilePreviewData> {
  const params = new URLSearchParams({ path: filePath });
  if (locator) params.set("locator", locator);
  return apiFetch<FilePreviewData>(`/api/files/preview?${params.toString()}`);
}

export function fetchDashboard(): Promise<DashboardData> {
  return apiFetch<DashboardData>("/api/dashboard");
}

export function fetchCases(filters?: {
  case_type?: string;
  severity?: string;
  status?: string;
  supplier_id?: string;
}): Promise<CaseSummary[]> {
  const params = new URLSearchParams();
  if (filters?.case_type) params.set("case_type", filters.case_type);
  if (filters?.severity) params.set("severity", filters.severity);
  if (filters?.status) params.set("status", filters.status);
  if (filters?.supplier_id) params.set("supplier_id", filters.supplier_id);
  const qs = params.toString();
  return apiFetch<CaseSummary[]>(`/api/cases${qs ? `?${qs}` : ""}`);
}

export function fetchCaseDetail(caseId: string): Promise<CaseDetail> {
  return apiFetch<CaseDetail>(`/api/cases/${encodeURIComponent(caseId)}`);
}

export function generateDraft(
  caseId: string,
  instruction?: string,
  draftTo?: string
): Promise<CaseDetail> {
  return apiFetch<CaseDetail>(`/api/cases/${encodeURIComponent(caseId)}/draft`, {
    method: "POST",
    body: JSON.stringify({
      instruction: instruction || null,
      draft_to: draftTo || null,
    }),
  });
}

export function approveCase(
  caseId: string,
  payload: {
    actor?: string;
    draft_to?: string;
    draft_subject?: string;
    draft_body?: string;
    use_llm_draft?: boolean;
    send_email?: boolean;
  }
): Promise<{ case_id: string; status: string; case: CaseDetail }> {
  return apiFetch(`/api/cases/${encodeURIComponent(caseId)}/approve`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateCaseStatus(
  caseId: string,
  payload: { status: string; actor?: string; note?: string }
): Promise<CaseDetail> {
  return apiFetch<CaseDetail>(
    `/api/cases/${encodeURIComponent(caseId)}/status`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function fetchAutopilotStatus(): Promise<{
  enabled: boolean;
  running: boolean;
  simulation_ends_at?: string | null;
}> {
  return apiFetch("/api/agents/autopilot");
}

export function setAutopilotEnabled(enabled: boolean): Promise<{
  enabled: boolean;
  running: boolean;
}> {
  return apiFetch("/api/agents/autopilot", {
    method: "POST",
    body: JSON.stringify({ enabled }),
  });
}

export function runAutopilot(
  dryRun = false,
  limit?: number
): Promise<{
  eligible: number;
  processed: Array<Record<string, unknown>>;
  dry_run: boolean;
  queued?: boolean;
  already_running?: boolean;
  message?: string;
}> {
  const payload: { dry_run: boolean; limit?: number } = { dry_run: dryRun };
  if (typeof limit === "number") {
    payload.limit = limit;
  }
  return apiFetch("/api/agents/run-autopilot", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function pollMail(): Promise<{
  fetched: number;
  processed: number;
  skipped: number;
  items: Array<Record<string, unknown>>;
}> {
  return apiFetch("/api/mail/poll", { method: "POST" });
}

export function triggerSync(
  fetchRemote = false,
  skipExtract = false
): Promise<Record<string, unknown>> {
  return apiFetch("/api/sync", {
    method: "POST",
    body: JSON.stringify({ fetch_remote: fetchRemote, skip_extract: skipExtract }),
  });
}

export function fetchBrief(refresh = false): Promise<ExecutiveBrief> {
  return apiFetch<ExecutiveBrief>(`/api/brief${refresh ? "?refresh=true" : ""}`);
}

export function fetchPolicies(): Promise<PolicyItem[]> {
  return apiFetch<PolicyItem[]>("/api/policies");
}

export function patchPolicy(
  policyKey: string,
  payload: {
    autonomy_mode?: string;
    threshold_eur?: number;
    enabled?: boolean | number;
  }
): Promise<PolicyItem> {
  return apiFetch<PolicyItem>(`/api/policies/${encodeURIComponent(policyKey)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function searchClauses(
  q: string,
  supplierId?: string,
  topK = 6
): Promise<SearchHit[]> {
  const params = new URLSearchParams({ q, top_k: String(topK) });
  if (supplierId) params.set("supplier_id", supplierId);
  return apiFetch<SearchHit[]>(`/api/search?${params.toString()}`);
}

export function fetchOnboard(): Promise<WorkspaceConfig> {
  return apiFetch<WorkspaceConfig>("/api/onboard");
}

export function saveOnboard(payload: {
  company_name: string;
  portal_url?: string;
  portal_token?: string;
  mail_address?: string;
  trigger_sync?: boolean;
}): Promise<{
  status: string;
  config: WorkspaceConfig;
  sync: Record<string, unknown> | null;
}> {
  return apiFetch("/api/onboard", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function subscribeEvents(
  onEvent: (evt: SseEvent) => void,
  onStateChange?: (connected: boolean) => void
): () => void {
  const es = new EventSource(`${API_BASE}/api/events`);
  es.onopen = () => onStateChange?.(true);
  es.onerror = () => onStateChange?.(false);
  es.onmessage = (msg) => {
    try {
      const parsed = JSON.parse(msg.data) as SseEvent;
      onEvent(parsed);
    } catch {
      // ignore malformed keepalives
    }
  };
  return () => {
    es.close();
    onStateChange?.(false);
  };
}

export function formatEur(val: number | null | undefined): string {
  if (val == null || Number.isNaN(val)) return "—";
  if (Math.abs(val) >= 1_000_000) {
    return `€${(val / 1_000_000).toFixed(2)}M`;
  }
  return new Intl.NumberFormat("en-IE", {
    style: "currency",
    currency: "EUR",
    maximumFractionDigits: 0,
  }).format(val);
}

export function formatNumber(val: number | null | undefined): string {
  if (val == null || Number.isNaN(val)) return "—";
  return new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 }).format(
    val
  );
}

export function formatTimeAgo(iso: string | null | undefined): string {
  if (!iso) return "";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleString("en-GB", {
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}
