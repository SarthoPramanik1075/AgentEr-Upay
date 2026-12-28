import type { ApiErrorBody } from "./types";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");

export class ApiError extends Error {
  status: number; code: string; details?: unknown;
  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message); this.status = status; this.code = code; this.details = details;
  }
}

/* The access token lives only in memory (never localStorage), so a script injected into the page cannot read it
   from storage. A page reload restores the session from the httpOnly refresh cookie through /auth/refresh. */
let accessToken: string | null = null;
export const tokenStore = {
  get(): string | null { return accessToken; },
  set(t: string) { accessToken = t; },
  clear() { accessToken = null; },
};
try { localStorage.removeItem("upay-token"); } catch { /* storage unavailable */ }   // tokens from older builds

type Opts = { method?: string; body?: unknown; signal?: AbortSignal };

async function send(path: string, opts: Opts): Promise<Response> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const token = tokenStore.get();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  try {
    return await fetch(`${API_URL}${path}`, {
      method: opts.method || "GET", headers, signal: opts.signal, credentials: "include",
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "network_error", "Cannot reach the server");
  }
}

let refreshing: Promise<boolean> | null = null;

/** Swap the refresh cookie for a new access token. Concurrent callers share one request (the cookie rotates). */
export function refreshSession(): Promise<boolean> {
  if (!refreshing) {
    refreshing = (async () => {
      try {
        const res = await send("/auth/refresh", { method: "POST" });
        if (!res.ok) { tokenStore.clear(); return false; }
        tokenStore.set((await res.json()).access_token);
        return true;
      } catch { return false; } finally { refreshing = null; }
    })();
  }
  return refreshing;
}

export async function api<T>(path: string, opts: Opts = {}): Promise<T> {
  let res = await send(path, opts);
  if (res.status === 401 && !path.startsWith("/auth/") && await refreshSession()) res = await send(path, opts);
  const text = await res.text();
  const data = text ? JSON.parse(text) : null;
  if (!res.ok) {
    const err = (data as ApiErrorBody | null)?.error;
    throw new ApiError(res.status, err?.code || "http_error", err?.message || res.statusText, err?.details);
  }
  return data as T;
}

/** Read a server-sent-events stream with fetch (EventSource cannot send the bearer token). Calls `onEvent` for every
 *  event and resolves with the number of events when the server ends the stream. A 401 is retried once after a
 *  session refresh; other failures reject. */
export async function streamEvents(path: string, onEvent: (kind: string, data: unknown) => void, signal: AbortSignal): Promise<number> {
  const open = () => {
    const headers: Record<string, string> = { Accept: "text/event-stream" };
    const token = tokenStore.get();
    if (token) headers.Authorization = `Bearer ${token}`;
    return fetch(`${API_URL}${path}`, { headers, signal, cache: "no-store", credentials: "include" });
  };
  let res: Response;
  try {
    res = await open();
    if (res.status === 401 && await refreshSession()) res = await open();
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "network_error", "Cannot reach the server");
  }
  if (!res.ok || !res.body) throw new ApiError(res.status, res.status === 401 ? "unauthorized" : "stream_error", res.statusText);
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "", count = 0;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return count;
    buf += value;
    let cut: number;
    while ((cut = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, cut); buf = buf.slice(cut + 2);
      let kind = "message"; const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event: ")) kind = line.slice(7);
        else if (line.startsWith("data: ")) data.push(line.slice(6));
      }
      if (data.length) { count++; onEvent(kind, JSON.parse(data.join("\n"))); }
    }
  }
}
