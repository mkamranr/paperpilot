/**
 * API client. The access token lives only in memory; the refresh token is an httpOnly cookie
 * the browser sends to /api/v1/auth. On a 401 the client refreshes once (single-flight) and
 * retries the request.
 */
import type { AuthResponse, UploadResult } from "@/types/api";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    // Validation errors carry {field, message}; rejected uploads carry per-file results.
    public details?: { field?: string; message: string; [k: string]: unknown }[],
  ) {
    super(message);
  }
}

let accessToken: string | null = null;
let refreshInFlight: Promise<AuthResponse | null> | null = null;
const listeners = new Set<(auth: AuthResponse | null) => void>();

export function setAccessToken(token: string | null) {
  accessToken = token;
}

export function onAuthChange(fn: (auth: AuthResponse | null) => void) {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

function readCookie(name: string): string | null {
  const match = document.cookie.split("; ").find((c) => c.startsWith(`${name}=`));
  return match ? decodeURIComponent(match.split("=")[1]) : null;
}

async function parseError(res: Response): Promise<ApiError> {
  try {
    const body = await res.json();
    const e = body.error ?? {};
    return new ApiError(res.status, e.code ?? "error", e.message ?? res.statusText, e.details);
  } catch {
    return new ApiError(res.status, "error", res.statusText || "Request failed");
  }
}

/** Refresh the session using the httpOnly cookie. Concurrent callers share one request. */
export function refreshSession(): Promise<AuthResponse | null> {
  if (!refreshInFlight) {
    refreshInFlight = (async () => {
      const csrf = readCookie("pp_csrf");
      if (!csrf) return null;
      const res = await fetch("/api/v1/auth/refresh", {
        method: "POST",
        credentials: "include",
        headers: { "X-CSRF-Token": csrf },
      });
      if (!res.ok) {
        setAccessToken(null);
        return null;
      }
      const auth = (await res.json()) as AuthResponse;
      setAccessToken(auth.access_token);
      return auth;
    })().finally(() => {
      refreshInFlight = null;
    });
  }
  return refreshInFlight.then((auth) => {
    listeners.forEach((l) => l(auth));
    return auth;
  });
}

type Options = { method?: string; body?: unknown; auth?: boolean; csrf?: boolean };

export async function api<T>(path: string, opts: Options = {}, retried = false): Promise<T> {
  const headers: Record<string, string> = {};
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  if (opts.auth !== false && accessToken) headers.Authorization = `Bearer ${accessToken}`;
  if (opts.csrf) headers["X-CSRF-Token"] = readCookie("pp_csrf") ?? "";

  const res = await fetch(`/api/v1${path}`, {
    method: opts.method ?? "GET",
    headers,
    credentials: "include",
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });

  if (res.status === 401 && opts.auth !== false && !retried) {
    const refreshed = await refreshSession();
    if (refreshed) return api<T>(path, opts, true);
  }
  if (!res.ok) throw await parseError(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** Fetch a binary resource with auth (used by the document viewer). */
export async function apiBlob(path: string, retried = false): Promise<Blob> {
  const res = await fetch(`/api/v1${path}`, {
    headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
    credentials: "include",
  });
  if (res.status === 401 && !retried && (await refreshSession())) return apiBlob(path, true);
  if (!res.ok) throw await parseError(res);
  return res.blob();
}

/** Multipart upload with progress (fetch has no upload progress, so this uses XHR). */
export function uploadFiles(
  files: File[],
  onProgress: (fraction: number) => void,
  retried = false,
): Promise<UploadResult> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f, f.name));
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/v1/documents/upload");
    xhr.withCredentials = true;
    if (accessToken) xhr.setRequestHeader("Authorization", `Bearer ${accessToken}`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onerror = () => reject(new ApiError(0, "network_error", "Network error. Check your connection."));
    xhr.onload = async () => {
      if (xhr.status === 401 && !retried && (await refreshSession())) {
        uploadFiles(files, onProgress, true).then(resolve, reject);
        return;
      }
      let body: { error?: { code?: string; message?: string; details?: ApiError["details"] } } & Partial<UploadResult> = {};
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        /* non-JSON (e.g. proxy error page) */
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as UploadResult);
      else
        reject(
          new ApiError(
            xhr.status,
            body.error?.code ?? "error",
            body.error?.message ?? (xhr.status === 413 ? "The upload is too large." : "Upload failed."),
            body.error?.details,
          ),
        );
    };
    xhr.send(form);
  });
}

/**
 * POST that answers with Server-Sent Events (chat streaming). EventSource can't POST or send
 * headers, so the stream is read with fetch. Refreshes the session once on 401.
 */
export async function postSSE(
  path: string,
  body: unknown,
  onEvent: (event: string, data: Record<string, unknown>) => void,
  signal?: AbortSignal,
  retried = false,
): Promise<void> {
  const res = await fetch(`/api/v1${path}`, {
    method: "POST",
    credentials: "include",
    signal,
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (res.status === 401 && !retried && (await refreshSession())) {
    return postSSE(path, body, onEvent, signal, true);
  }
  if (!res.ok || !res.body) throw await parseError(res);
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    let idx;
    while ((idx = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      let event = "message";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      if (data) onEvent(event, JSON.parse(data));
    }
  }
}
