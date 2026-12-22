import type {
  DemoPersona,
  DemoTokenResponse,
  ExceptionDecisionResponse,
  ExceptionDetailResponse,
  JournalEntryItem,
  ReconciliationExceptionItem,
  TriggerRunResponse,
  UserProfile,
} from "./types";

export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") || "http://localhost:20800";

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

  const res = await fetch(`${API_BASE_URL}${path}`, {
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
