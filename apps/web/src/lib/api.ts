/**
 * API client. The access token lives in memory only; the refresh token is an HttpOnly cookie
 * that the browser sends to /api/v1/auth on its own.
 */

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details: Record<string, unknown> | null = null,
  ) {
    super(message);
  }
}

let accessToken: string | null = null;
let refreshing: Promise<boolean> | null = null;
let sessionEnded: (() => void) | null = null;

/** Register the sign-out handler for expired, revoked, or disabled sessions. */
export function onSessionEnded(handler: (() => void) | null) {
  sessionEnded = handler;
}

/** Use Web Locks to serialize refresh-cookie rotation across tabs when supported. */
async function oneTabAtATime<T>(work: () => Promise<T>): Promise<T> {
  if (typeof navigator === "undefined" || !navigator.locks) return work();
  return await navigator.locks.request("knowledge-refresh", work);
}

export function setAccessToken(token: string | null) {
  accessToken = token;
}

/** Resolve a current bearer token for the native chat runtime's requests. */
export async function chatHeaders(): Promise<Record<string, string>> {
  if (!accessToken || tokenExpiring(accessToken)) await refreshAccessToken();
  return accessToken ? { Authorization: `Bearer ${accessToken}` } : {};
}

function tokenExpiring(token: string): boolean {
  try {
    return JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))).exp * 1000 < Date.now() + 30_000;
  } catch {
    return true;
  }
}

/** Gets a new access token from the refresh cookie; concurrent callers share one request. A 401
 * ends the session; another failure keeps it for the next try. */
export function refreshAccessToken(): Promise<boolean> {
  refreshing ??= oneTabAtATime(async () => {
    const before = accessToken;
    const response = await fetch("/api/v1/auth/refresh", { method: "POST" });
    // A login that finished during this request keeps its token.
    if (accessToken !== before) return accessToken !== null;
    if (response.ok) {
      accessToken = (await response.json()).access_token;
    } else if (response.status === 401) {
      accessToken = null;
      sessionEnded?.();
    }
    return response.ok;
  }).finally(() => {
    refreshing = null;
  });
  return refreshing;
}

/** Ends the session after any refresh in flight, so no rotated cookie outlives the logout. */
export function endSession(): Promise<void> {
  return oneTabAtATime(async () => {
    await refreshing?.catch(() => false);
    accessToken = null;
    await fetch("/api/v1/auth/logout", { method: "POST" }).catch(() => undefined);
  });
}

async function toApiError(response: Response): Promise<ApiError> {
  try {
    const { error } = await response.json();
    return new ApiError(response.status, error.code, error.message, error.details);
  } catch {
    return new ApiError(response.status, "UNEXPECTED", `Request failed (${response.status}).`);
  }
}

function endExpiredSession(error: ApiError): void {
  if (error.status === 401 && !["INVALID_CREDENTIALS", "TOKEN_EXPIRED"].includes(error.code)) sessionEnded?.();
}

export async function apiFetch(path: string, init: RequestInit = {}, retry = true): Promise<Response> {
  const headers = new Headers(init.headers);
  if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
  if (typeof init.body === "string") headers.set("Content-Type", "application/json");

  const response = await fetch(`/api/v1${path}`, { ...init, headers });
  if (response.ok) return response;

  const error = await toApiError(response);
  if (retry && error.code === "TOKEN_EXPIRED" && (await refreshAccessToken())) {
    return apiFetch(path, init, false);
  }
  endExpiredSession(error);
  throw error;
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await apiFetch(path, init);
  return response.status === 204 ? (undefined as T) : response.json();
}

export function post<T>(path: string, body?: unknown): Promise<T> {
  return api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
}

export function patch<T>(path: string, body: unknown): Promise<T> {
  return api<T>(path, { method: "PATCH", body: JSON.stringify(body) });
}

export function remove(path: string): Promise<void> {
  return api<void>(path, { method: "DELETE" });
}

/** Uploads with XMLHttpRequest, which reports upload progress. */
export function upload<T>(
  path: string,
  form: FormData,
  onProgress: (percent: number) => void,
  retry = true,
): Promise<T> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", `/api/v1${path}`);
    if (accessToken) request.setRequestHeader("Authorization", `Bearer ${accessToken}`);
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(Math.round((event.loaded / event.total) * 100));
    };
    request.onerror = () => reject(new ApiError(0, "NETWORK", "The upload was interrupted."));
    request.onload = async () => {
      // Every way out settles the promise, so a failed refresh can't leave the upload pending.
      try {
        const response = new Response(request.responseText, { status: request.status });
        if (request.status < 300) return resolve(await response.json());
        const error = await toApiError(response);
        if (retry && error.code === "TOKEN_EXPIRED" && (await refreshAccessToken())) {
          return resolve(await upload<T>(path, form, onProgress, false));
        }
        endExpiredSession(error);
        reject(error);
      } catch (error) {
        reject(error);
      }
    };
    request.send(form);
  });
}
