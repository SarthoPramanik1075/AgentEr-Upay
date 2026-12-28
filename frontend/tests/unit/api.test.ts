import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type Call = { url: string; init: RequestInit };
let calls: Call[];

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const stream = (chunks: string[]) => new Response(new ReadableStream({
  start(c) { const enc = new TextEncoder(); for (const x of chunks) c.enqueue(enc.encode(x)); c.close(); },
}), { status: 200, headers: { "content-type": "text/event-stream" } });

async function load(responder: (c: Call) => Response) {
  vi.resetModules();
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => { const c = { url, init }; calls.push(c); return responder(c); }));
  return import("@/lib/api");
}
beforeEach(() => vi.stubGlobal("localStorage", { removeItem: () => undefined }));
afterEach(() => vi.unstubAllGlobals());

describe("streamEvents", () => {
  it("parses events split across chunks and multi-line data", async () => {
    const m = await load(() => stream(['event: sim\ndata: {"date":', ' "2025-09-02"}\n\n: ping\n\nevent: pipe', 'line\ndata: {"id":1,\ndata: "status":"done"}\n\n']));
    const got: [string, unknown][] = [];
    const n = await m.streamEvents("/sim/stream", (k, d) => got.push([k, d]), new AbortController().signal);
    expect(n).toBe(2);
    expect(got).toEqual([["sim", { date: "2025-09-02" }], ["pipeline", { id: 1, status: "done" }]]);
  });
  it("sends the bearer token and refreshes once on 401", async () => {
    let first = true;
    const m = await load((c) => {
      if (c.url.endsWith("/auth/refresh")) return json(200, { access_token: "fresh" });
      if (first) { first = false; return json(401, { error: { code: "unauthorized", message: "expired" } }); }
      return stream(["event: sim\ndata: {}\n\n"]);
    });
    m.tokenStore.set("stale");
    await m.streamEvents("/sim/stream", () => undefined, new AbortController().signal);
    const auth = calls.filter((c) => c.url.endsWith("/sim/stream")).map((c) => (c.init.headers as Record<string, string>).Authorization);
    expect(auth).toEqual(["Bearer stale", "Bearer fresh"]);
  });
});

describe("api", () => {
  it("keeps the token in memory, not localStorage", async () => {
    const m = await load(() => json(200, {}));
    m.tokenStore.set("t1");
    expect(m.tokenStore.get()).toBe("t1");
    m.tokenStore.clear();
    expect(m.tokenStore.get()).toBeNull();
  });
  it("shares one refresh between concurrent 401s, then retries each request", async () => {
    let refreshed = false;
    const m = await load((c) => {
      if (c.url.endsWith("/auth/refresh")) { refreshed = true; return json(200, { access_token: "new" }); }
      return refreshed ? json(200, { ok: c.url }) : json(401, { error: { code: "unauthorized", message: "expired" } });
    });
    const [a, b] = await Promise.all([m.api<{ ok: string }>("/a"), m.api<{ ok: string }>("/b")]);
    expect(a.ok).toMatch(/\/a$/);
    expect(b.ok).toMatch(/\/b$/);
    expect(calls.filter((c) => c.url.endsWith("/auth/refresh"))).toHaveLength(1);
    expect(calls.every((c) => c.init.credentials === "include")).toBe(true);
  });
  it("surfaces the error envelope and does not refresh auth routes", async () => {
    const m = await load(() => json(401, { error: { code: "invalid_credentials", message: "Wrong username or password" } }));
    await expect(m.api("/auth/login", { method: "POST", body: {} })).rejects.toMatchObject({ status: 401, code: "invalid_credentials" });
    expect(calls).toHaveLength(1);
  });
  it("reports a network failure as status 0", async () => {
    vi.resetModules();
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    const m = await import("@/lib/api");
    await expect(m.api("/x")).rejects.toMatchObject({ status: 0, code: "network_error" });
  });
});
