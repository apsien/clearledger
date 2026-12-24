import type {
  AuditEventItem,
  DemoPersona,
  DemoTokenResponse,
  ExceptionDecisionResponse,
  ExceptionDetailResponse,
  JournalEntryItem,
  OverviewMetricsResponse,
  ReconciliationExceptionItem,
  ShadowComparisonItem,
  ShadowSummaryResponse,
  TriggerRunResponse,
  UpdateRolloutModeResponse,
  UserProfile,
} from "./types";

declare global {
  interface Window {
    __CLEARLEDGER_CONFIG__?: {
      apiUrl?: string;
      grafanaUrl?: string;
    };
  }
}

export function getApiBaseUrl(): string {
  if (typeof window !== "undefined") {
    const runtimeUrl = window.__CLEARLEDGER_CONFIG__?.apiUrl;
    if (runtimeUrl && runtimeUrl.trim()) {
      return runtimeUrl.replace(/\/$/, "");
    }
  }
  const env = process.env;
  return (env["API_PUBLIC_URL"] || env["NEXT_PUBLIC_API_URL"] || "http://localhost:20800").replace(
    /\/$/,
    "",
  );
}

export function getGrafanaUrl(): string {
  if (typeof window !== "undefined") {
    const runtimeUrl = window.__CLEARLEDGER_CONFIG__?.grafanaUrl;
    if (runtimeUrl && runtimeUrl.trim()) {
      return runtimeUrl;
    }
  }
  const apiUrl = getApiBaseUrl();
  return apiUrl.startsWith("https://") ? `${apiUrl}/grafana/` : "http://localhost:20301";
}

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

async function requestJson<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null,
): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const res = await fetch(`${getApiBaseUrl()}${path}`, {
    ...options,
    headers,
    cache: "no-store",
  });

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = (await res.json()) as { detail?: string };
      if (typeof body.detail === "string" && body.detail.trim()) {
        detail = body.detail;
      }
    } catch {
      // Ignore non-JSON error bodies
    }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}

export async function fetchDemoPersonas(): Promise<DemoPersona[]> {
  const data = await requestJson<{ personas: DemoPersona[] }>("/auth/demo/personas");
  return data.personas;
}

export async function issueDemoToken(
  username: string,
  password: string,
): Promise<DemoTokenResponse> {
  return requestJson<DemoTokenResponse>("/auth/demo/token", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
}

export async function fetchCurrentUser(token: string): Promise<UserProfile> {
  return requestJson<UserProfile>("/api/v1/auth/me", {}, token);
}

export async function triggerReconciliationRun(
  token: string,
  params: { entity_code?: string; shadow_enabled?: boolean } = {},
): Promise<TriggerRunResponse> {
  return requestJson<TriggerRunResponse>(
    "/api/v1/reconciliation/runs",
    {
      method: "POST",
      body: JSON.stringify(params),
    },
    token,
  );
}

export async function fetchExceptions(
  token: string,
  filters: {
    entity_code?: string;
    status?: string;
    exception_type?: string;
    limit?: number;
  } = {},
): Promise<ReconciliationExceptionItem[]> {
  const qs = new URLSearchParams();
  if (filters.entity_code) qs.set("entity_code", filters.entity_code);
  if (filters.status) qs.set("status", filters.status);
  if (filters.exception_type) qs.set("exception_type", filters.exception_type);
  qs.set("limit", String(filters.limit ?? 100));
  return requestJson<ReconciliationExceptionItem[]>(
    `/api/v1/exceptions?${qs.toString()}`,
    {},
    token,
  );
}

export async function fetchExceptionDetail(
  token: string,
  exceptionId: string,
): Promise<ExceptionDetailResponse> {
  return requestJson<ExceptionDetailResponse>(
    `/api/v1/exceptions/${exceptionId}`,
    {},
    token,
  );
}

export async function submitExceptionDecision(
  token: string,
  exceptionId: string,
  payload: { decision: "approve" | "reject" | "escalate"; notes: string },
): Promise<ExceptionDecisionResponse> {
  return requestJson<ExceptionDecisionResponse>(
    `/api/v1/exceptions/${exceptionId}/decision`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token,
  );
}

export async function fetchJournalEntries(
  token: string,
  entityCode?: string,
): Promise<JournalEntryItem[]> {
  const qs = new URLSearchParams();
  if (entityCode) qs.set("entity_code", entityCode);
  qs.set("limit", "100");
  return requestJson<JournalEntryItem[]>(
    `/api/v1/journal-entries?${qs.toString()}`,
    {},
    token,
  );
}

export async function fetchOverviewMetrics(
  token: string,
  entityCode?: string,
): Promise<OverviewMetricsResponse> {
  const qs = new URLSearchParams();
  if (entityCode) qs.set("entity_code", entityCode);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<OverviewMetricsResponse>(`/api/v1/overview/metrics${suffix}`, {}, token);
}

export async function fetchAuditEvents(
  token: string,
  filters: { entity_code?: string; action?: string; limit?: number } = {},
): Promise<AuditEventItem[]> {
  const qs = new URLSearchParams();
  if (filters.entity_code) qs.set("entity_code", filters.entity_code);
  if (filters.action) qs.set("action", filters.action);
  qs.set("limit", String(filters.limit ?? 150));
  return requestJson<AuditEventItem[]>(`/api/v1/audit-events?${qs.toString()}`, {}, token);
}

export async function fetchAuditBundle(
  token: string,
  exceptionId: string,
): Promise<Record<string, unknown>> {
  return requestJson<Record<string, unknown>>(
    `/api/v1/exceptions/${exceptionId}/audit-bundle`,
    {},
    token,
  );
}

export async function fetchShadowSummary(
  token: string,
  entityCode?: string,
): Promise<ShadowSummaryResponse> {
  const qs = new URLSearchParams();
  if (entityCode) qs.set("entity_code", entityCode);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<ShadowSummaryResponse>(`/api/v1/shadow/summary${suffix}`, {}, token);
}

export async function fetchShadowComparisons(
  token: string,
  entityCode?: string,
): Promise<ShadowComparisonItem[]> {
  const qs = new URLSearchParams();
  if (entityCode) qs.set("entity_code", entityCode);
  qs.set("limit", "100");
  return requestJson<ShadowComparisonItem[]>(
    `/api/v1/shadow/comparisons?${qs.toString()}`,
    {},
    token,
  );
}

export async function updateRolloutMode(
  token: string,
  payload: {
    rollout_mode: "shadow" | "hitl_copilot" | "auto_post";
    shadow_mode_enabled?: boolean;
  },
): Promise<UpdateRolloutModeResponse> {
  return requestJson<UpdateRolloutModeResponse>(
    "/api/v1/shadow/rollout-mode",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    token,
  );
}
