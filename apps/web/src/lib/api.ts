// Typed fetch wrapper for the GBO-IP API (same-origin /api/v1, proxied by Next).
// Every failure surfaces the server's error code and request ID — never a fake success.

export type FieldError = { field: string; message: string };

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly details: Record<string, unknown> | undefined;
  readonly fieldErrors: FieldError[];

  constructor(init: {
    status: number;
    code: string;
    message: string;
    requestId: string | null;
    details?: Record<string, unknown>;
    fieldErrors?: FieldError[];
  }) {
    super(init.message);
    this.name = "ApiError";
    this.status = init.status;
    this.code = init.code;
    this.requestId = init.requestId;
    this.details = init.details;
    this.fieldErrors = init.fieldErrors ?? [];
  }
}

export const DEV_HEADER = "X-Dev-Employee-Code";
const DEV_STORAGE_KEY = "gbo.devEmployeeCode";

export function authMode(): "dev" | "oidc" {
  return process.env.NEXT_PUBLIC_GBO_AUTH_MODE === "dev" ? "dev" : "oidc";
}

// Development-only identity. Kept in sessionStorage (cleared when the tab closes);
// it is a convenience for local work, not a system of record or a credential.
export function getDevEmployeeCode(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage.getItem(DEV_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setDevEmployeeCode(code: string | null): void {
  if (typeof window === "undefined") return;
  try {
    if (code) window.sessionStorage.setItem(DEV_STORAGE_KEY, code);
    else window.sessionStorage.removeItem(DEV_STORAGE_KEY);
  } catch {
    // Storage unavailable (private mode): the user will simply need to sign in again.
  }
}

export type ApiOptions = {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  idempotencyKey?: string;
  ifMatch?: string;
  query?: Record<string, string | number | boolean | readonly string[] | undefined | null>;
  signal?: AbortSignal;
};

export type ApiResponse<T> = { data: T; status: number; headers: Headers };

export function buildUrl(path: string, query?: ApiOptions["query"]): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (Array.isArray(value)) value.forEach((item) => params.append(key, String(item)));
    else if (value !== undefined && value !== null && value !== "" && value !== false)
      params.set(key, String(value));
  }
  const qs = params.toString();
  return `/api/v1${path}${qs ? `?${qs}` : ""}`;
}

export async function parseError(response: Response): Promise<ApiError> {
  const requestId = response.headers.get("X-Request-ID");
  try {
    const body = (await response.json()) as {
      code?: string;
      message?: string;
      request_id?: string;
      details?: Record<string, unknown>;
      field_errors?: FieldError[];
    };
    return new ApiError({
      status: response.status,
      code: body.code ?? `HTTP_${response.status}`,
      message: body.message ?? response.statusText,
      requestId: body.request_id || requestId,
      details: body.details,
      fieldErrors: body.field_errors,
    });
  } catch {
    return new ApiError({
      status: response.status,
      code: `HTTP_${response.status}`,
      message:
        response.status >= 500
          ? "The server could not be reached or returned an unexpected response."
          : response.statusText || "Request failed",
      requestId,
    });
  }
}

/** The sign-in header for requests made outside `api()` (file upload and download). */
export function authHeaders(): Record<string, string> {
  if (authMode() !== "dev") return {};
  const code = getDevEmployeeCode();
  return code ? { [DEV_HEADER]: code } : {};
}

export async function api<T>(path: string, options: ApiOptions = {}): Promise<ApiResponse<T>> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (options.idempotencyKey) headers["Idempotency-Key"] = options.idempotencyKey;
  if (options.ifMatch) headers["If-Match"] = options.ifMatch;
  if (authMode() === "dev") {
    const code = getDevEmployeeCode();
    if (code) headers[DEV_HEADER] = code;
  }

  let response: Response;
  try {
    response = await fetch(buildUrl(path, options.query), {
      method: options.method ?? "GET",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal,
      cache: "no-store",
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError({
      status: 0,
      code: "NETWORK_ERROR",
      message: "Could not reach the GBO-IP server. Check your connection and try again.",
      requestId: null,
    });
  }

  if (!response.ok) throw await parseError(response);
  const data = (response.status === 204 ? undefined : await response.json()) as T;
  return { data, status: response.status, headers: response.headers };
}

export function newIdempotencyKey(): string {
  return `web-${crypto.randomUUID()}`;
}

// ---- API types used by the phase-1 screens --------------------------------

export type Me = {
  employee_id: string;
  employee_code: string | null;
  full_name: string;
  auth_method: string;
  mfa_verified: boolean;
  roles: string[];
  permissions: string[];
  grants: { role: string; permission: string; scope_type: string; scope_id: string | null }[];
};

export type PageMeta = { page: number; page_size: number; total: number; has_more: boolean };

export type RoleAssignment = {
  id: string;
  role_code: string;
  role_name: string;
  scope_type: string;
  scope_id: string | null;
  granted_at: string;
  granted_by: string | null;
};

export type Employee = {
  id: string;
  employee_code: string | null;
  full_name: string;
  work_email: string | null;
  phone: string | null;
  employment_status: string;
  idp_issuer: string | null;
  idp_subject: string | null;
  row_version: number;
  created_at: string;
  updated_at: string;
  role_assignments: RoleAssignment[];
};

export type Role = {
  id: string;
  code: string;
  name: string;
  description: string | null;
  is_active: boolean;
  permissions: string[];
};

export type AuditEvent = {
  id: string;
  actor_id: string | null;
  actor_type: string;
  action: string;
  entity_type: string;
  entity_id: string | null;
  occurred_at: string;
  request_id: string | null;
  reason: string | null;
  change_summary: { before: Record<string, unknown> | null; after: Record<string, unknown> | null };
};
