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
// After a logout, only a login starts a session again, even when the logout request failed.
let loggedOut = false;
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
  if (token) loggedOut = false;
}

/** Resolve a current bearer token for the native chat runtime's requests. */
export async function chatHeaders(): Promise<Record<string, string>> {
  if (!accessToken || expiresSoon(accessToken)) await refreshAccessToken();
  return accessToken ? { Authorization: `Bearer ${accessToken}` } : {};
}

/** Whether the token expires within 30 seconds; a token without a readable expiry goes as it is,
 * and the API decides. */
function expiresSoon(token: string): boolean {
  try {
    const { exp } = JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")));
    return typeof exp === "number" && exp * 1000 < Date.now() + 30_000;
  } catch {
    return false;
  }
}

/** Gets a new access token from the refresh cookie; concurrent callers share one request. A 401
 * ends the session; another failure keeps it for the next try. */
export function refreshAccessToken(): Promise<boolean> {
  refreshing ??= oneTabAtATime(async () => {
    if (loggedOut) return false;
    const before = accessToken;
    const response = await fetch("/api/v1/auth/refresh", { method: "POST" });
    const token: string | null = response.ok ? (await response.json()).access_token : null;
    // A logout or login that finished while this request ran decides the session.
    if (loggedOut) return false;
    if (accessToken !== before) return accessToken !== null;
    if (token) {
      accessToken = token;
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

/** Ends the session after a refresh already in flight, so no rotated cookie outlives the logout. A
 * refresh asked for later waits behind the logout, which therefore never waits for it. */
export function endSession(): Promise<void> {
  loggedOut = true;
  const inFlight = refreshing;
  return oneTabAtATime(async () => {
    await inFlight?.catch(() => false);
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

/** The token for a request. One about to expire is renewed first, so requests around its expiry
 * share one renewal instead of failing together. */
async function requestToken(): Promise<string | null> {
  if (accessToken && expiresSoon(accessToken)) await refreshAccessToken();
  return accessToken;
}

/** Whether a request rejected for an expired `sent` token can go again: another request may have
 * renewed the token meanwhile, or a renewal now succeeds. */
async function renewed(sent: string | null): Promise<boolean> {
  return (accessToken !== null && accessToken !== sent) || (await refreshAccessToken());
}

export async function apiFetch(path: string, init: RequestInit = {}, retry = true): Promise<Response> {
  const sent = await requestToken();
  const headers = new Headers(init.headers);
  if (sent) headers.set("Authorization", `Bearer ${sent}`);
  if (typeof init.body === "string") headers.set("Content-Type", "application/json");

  const response = await fetch(`/api/v1${path}`, { ...init, headers });
  if (response.ok) return response;

  const error = await toApiError(response);
  if (retry && error.code === "TOKEN_EXPIRED" && (await renewed(sent))) return apiFetch(path, init, false);
  endExpiredSession(error);
  throw error;
}

/** The message for a chat run that failed before streaming. The chat runtime's HTTP errors carry
 * their status and error body; one that ends the session signs the app out. */
export function runFailure(error: unknown): string {
  const { status, payload } = (error ?? {}) as { status?: unknown; payload?: unknown };
  if (typeof status !== "number") return "The connection was interrupted. Try again.";
  const body = (payload ?? {}) as { error?: { code?: unknown; message?: unknown } };
  const failure = new ApiError(
    status,
    typeof body.error?.code === "string" ? body.error.code : "UNEXPECTED",
    typeof body.error?.message === "string" ? body.error.message : `The chat request failed (${status}).`,
  );
  endExpiredSession(failure);
  return failure.message;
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

/** Uploads with XMLHttpRequest, which reports upload progress; `signal` cancels the upload. */
export async function upload<T>(
  path: string,
  form: FormData,
  onProgress: (percent: number) => void,
  signal?: AbortSignal,
  retry = true,
): Promise<T> {
  const sent = await requestToken();
  return new Promise((resolve, reject) => {
    const cancelled = () => reject(new ApiError(0, "CANCELLED", "The upload was cancelled."));
    if (signal?.aborted) return cancelled();
    const request = new XMLHttpRequest();
    const abort = () => request.abort();
    signal?.addEventListener("abort", abort, { once: true });
    request.open("POST", `/api/v1${path}`);
    if (sent) request.setRequestHeader("Authorization", `Bearer ${sent}`);
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(Math.round((event.loaded / event.total) * 100));
    };
    request.onerror = () => reject(new ApiError(0, "NETWORK", "The upload was interrupted."));
    request.onabort = cancelled;
    request.onloadend = () => signal?.removeEventListener("abort", abort);
    request.onload = async () => {
      // Every way out settles the promise, so a failed refresh can't leave the upload pending.
      try {
        const response = new Response(request.responseText, { status: request.status });
        if (request.status < 300) return resolve(await response.json());
        const error = await toApiError(response);
        if (retry && error.code === "TOKEN_EXPIRED" && (await renewed(sent))) {
          return resolve(await upload<T>(path, form, onProgress, signal, false));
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
