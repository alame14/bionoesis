// @vitest-environment node
import { once } from "node:events";
import { createServer as createHttpServer, type Server, type ServerResponse } from "node:http";
import { afterAll, afterEach, beforeAll, expect, test, vi } from "vitest";
import { createServer as createViteServer, type ViteDevServer } from "vite";
import { liveConfig as config } from "../vite.config";
import { queryRequest } from "../src/contracts";
import { live } from "../src/providers/live";
import fixture from "./fixtures/direct.json";

const request = queryRequest.parse({ question: fixture.question, protein: fixture.protein.input });
const envelope = { experiment_id: fixture.experiment_id, timestamp: fixture.timestamp, event_schema_version: "1.0" };
const started = { ...envelope, type: "started", sequence: 1,
  data: { api_version: "1", mode: "direct", result_schema_version: "1.0" } };
const chunks = [" é", "🧬\n "].map((text, index) => ({
  ...envelope, type: "chunk", sequence: index + 2, data: { text },
}));
const completed = { ...envelope, type: "completed", sequence: 4,
  data: { api_version: "1", delivery: { provider: "live" }, result: fixture } };
const lines = (...events: unknown[]) => events.map(event => JSON.stringify(event) + "\n").join("");

let behavior: "hold" | "complete" | "no_terminal";
let activeResponse: ServerResponse;
const backend = createHttpServer((req, res) => {
  if (req.url === "/api/v1/health") {
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ status: "ok", version: "test", busy: false }));
    return;
  }
  req.resume();
  activeResponse = res;
  res.writeHead(200, { "Content-Type": "application/x-ndjson" });
  res.write(lines(started, ...chunks));
  if (behavior === "complete") res.end(lines(completed));
  if (behavior === "no_terminal") res.end();
});
let vite: ViteDevServer | undefined;
let downstream: Server | undefined;
let upstream: number;
let proxyPort: number;
const httpFetch = globalThis.fetch;

async function listen(server: Server, port = 0) {
  const ready = once(server, "listening");
  server.listen(port, "127.0.0.1");
  await ready;
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("Missing HTTP listener address");
  return address.port;
}

async function close(server?: Server) {
  if (!server?.listening) return;
  const closed = once(server, "close");
  server.close();
  server.closeAllConnections();
  await closed;
}

function useHttp(port: number) {
  vi.stubGlobal("fetch", (path: string, init?: RequestInit) =>
    httpFetch(new URL(path, `http://127.0.0.1:${port}`), init));
}

async function bounded<T>(operation: Promise<T>) {
  let timer: ReturnType<typeof setTimeout>;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error("Client stream did not settle after upstream disconnect")), 1500);
  });
  try { return await Promise.race([operation, timeout]); }
  finally { clearTimeout(timer!); }
}

beforeAll(async () => {
  upstream = await listen(backend);
  const route = config.server?.proxy?.["/api"];
  if (!route) throw new Error("Missing Vite API proxy configuration");
  vite = await createViteServer({
    configFile: false, appType: "custom", logLevel: "silent",
    optimizeDeps: { noDiscovery: true, include: [] },
    server: {
      ...config.server, middlewareMode: true, ws: false, hmr: false, watch: null,
      proxy: { "/api": {
        ...(typeof route === "string" ? { changeOrigin: true } : route),
        target: `http://127.0.0.1:${upstream}`,
      } },
    },
  });
  downstream = createHttpServer(vite.middlewares);
  proxyPort = await listen(downstream);
});

afterEach(() => {
  vi.unstubAllGlobals();
  if (activeResponse && !activeResponse.writableFinished) activeResponse.destroy();
});
afterAll(async () => {
  try { await Promise.all([close(downstream), close(backend)]); }
  finally { await vite?.close(); }
});

test.each(["direct", "via Vite"])("reports a transport interruption %s after the valid prefix", async route => {
  behavior = "hold";
  useHttp(route === "direct" ? upstream : proxyPort);
  const control = new AbortController();
  const stream = live.execute(request, control.signal);
  try {
    for (const event of [started, ...chunks]) {
      await expect(bounded(stream.next())).resolves.toEqual({ done: false, value: event });
    }
    activeResponse.destroy();
    await expect(bounded(stream.next())).rejects.toMatchObject({ reason: "transport_interrupted", httpStatus: 200 });
    await expect(live.health(AbortSignal.timeout(1500))).resolves.toMatchObject({ status: "ok" });
  } finally {
    control.abort();
    await stream.return(undefined);
  }
});

test.each(["complete", "no_terminal"] as const)("preserves clean HTTP completion via Vite: %s", async outcome => {
  behavior = outcome;
  useHttp(proxyPort);
  const stream = live.execute(request, AbortSignal.timeout(1500));
  for (const event of [started, ...chunks]) {
    await expect(stream.next()).resolves.toEqual({ done: false, value: event });
  }
  if (outcome === "complete") {
    await expect(stream.next()).resolves.toEqual({ done: false, value: completed });
    await expect(stream.next()).resolves.toMatchObject({ done: true });
  } else {
    await expect(stream.next()).rejects.toMatchObject({ reason: "missing_terminal", httpStatus: 200 });
  }
});

test("closing the client stream still closes the upstream response", async () => {
  behavior = "hold";
  useHttp(proxyPort);
  const control = new AbortController();
  const stream = live.execute(request, control.signal);
  try {
    await expect(bounded(stream.next())).resolves.toEqual({ done: false, value: started });
    const closed = once(activeResponse, "close");
    control.abort();
    await bounded(closed);
    expect(activeResponse.writableFinished).toBe(false);
  } finally {
    control.abort();
    await stream.return(undefined);
  }
});

test("keeps the HTTP 502 before headers and reaches the backend again after restart", async () => {
  useHttp(proxyPort);
  await close(backend);
  try {
    const stream = live.execute(request, AbortSignal.timeout(1500));
    await expect(stream.next()).rejects.toMatchObject({ reason: "http_rejected", httpStatus: 502 });
    await expect(live.health(AbortSignal.timeout(1500))).rejects.toThrow("API discovery unavailable");
  } finally { await listen(backend, upstream); }
  await expect(live.health(AbortSignal.timeout(1500))).resolves.toMatchObject({ status: "ok", busy: false });
});
