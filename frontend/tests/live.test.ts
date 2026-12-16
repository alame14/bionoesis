import { afterEach, expect, test, vi } from "vitest";
import { live } from "../src/providers/live";
import { queryRequest } from "../src/contracts";
import fixture from "./fixtures/direct.json";

const request = queryRequest.parse({ question: fixture.question, protein: fixture.protein.input });
const envelope = { experiment_id: fixture.experiment_id, timestamp: fixture.timestamp, event_schema_version: "1.0" };
const started = { ...envelope, type: "started", sequence: 1, data: { api_version: "1", mode: "direct", result_schema_version: "1.0" } };
const chunk = { ...envelope, type: "chunk", sequence: 2, data: { text: fixture.answer } };
const completed = { ...envelope, type: "completed", sequence: 3, data: { api_version: "1", delivery: { provider: "live" }, result: fixture } };
const failure = { ...envelope, type: "error", sequence: 3, data: { api_version: "1", experiment_id: fixture.experiment_id,
  http_status: 503, error: { code: "dependency_unavailable", message: "Unavailable" } } };
const lines = (...events: unknown[]) => events.map(event => JSON.stringify(event) + "\r\n").join("");
afterEach(() => vi.unstubAllGlobals());

function deliver(raw: string, split = false) {
  const bytes = new TextEncoder().encode(raw);
  const body = new ReadableStream({ start(controller) {
    if (split) for (const byte of bytes) controller.enqueue(Uint8Array.of(byte));
    else controller.enqueue(bytes);
    controller.close();
  } });
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(body, { headers: { "content-type": "application/x-ndjson" } })));
  return body;
}
async function collect() {
  const events = [];
  for await (const event of live.execute(request, new AbortController().signal)) events.push(event);
  return events;
}
test.each([true, false])("preserves UTF-8 fragments and validates the terminal at EOF, split=%s", async split => {
  const body = deliver(lines(started, chunk, completed), split);
  const events = await collect();
  expect(events.map(e => e.type)).toEqual(["started", "chunk", "completed"]);
  expect(events[1].data).toEqual({ text: fixture.answer });
  expect(body.locked).toBe(false);
  expect(fetch).toHaveBeenCalledTimes(1);
});
test.each([
  "", lines(started, chunk), lines(started, chunk, completed).trimEnd(), "not json\n",
  lines(chunk), lines(started, started), lines(started, { ...chunk, sequence: 4 }),
  lines(started, { ...chunk, experiment_id: "bad" }), lines({ ...started, event_schema_version: "2" }),
  lines(started, { ...chunk, type: "other" }), lines(started, chunk, completed, failure),
  lines(started, { ...chunk, data: { text: "different" } }, completed),
])("rejects a malformed or incomplete stream (%#)", async raw => {
  const body = deliver(raw);
  await expect(collect()).rejects.toThrow();
  expect(body.locked).toBe(false);
  expect(fetch).toHaveBeenCalledTimes(1);
});
test("delivers an error after partial text without accepting a public result", async () => {
  deliver(lines(started, chunk, failure));
  expect((await collect()).map(e => e.type)).toEqual(["started", "chunk", "error"]);
});
test.each([409, 422, 503])("keeps pre-admission HTTP %i distinct from stream errors", async status => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ ...failure.data, experiment_id: null }, { status })));
  await expect(collect()).rejects.toThrow(`HTTP rejection ${status}`);
  expect(fetch).toHaveBeenCalledTimes(1);
});
test("rejects an HTML response even after HTTP 200", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("<html/>")));
  await expect(collect()).rejects.toThrow("Expected an HTTP 200 NDJSON");
});

test("sends the nine requested options as JSON without client rewrites", async () => {
  const payload = queryRequest.parse({ protein: "TEST", question: " Synthetic question? ", mode: "hybrid",
    model: "alternate-model", language: "fr", max_tokens: 96, limit: 3, top_k: 2, abstracts_only: true });
  const post = vi.fn().mockResolvedValue(Response.json({ ...failure.data, experiment_id: null }, { status: 422 }));
  vi.stubGlobal("fetch", post);
  const { signal } = new AbortController();
  await expect(live.execute(payload, signal).next()).rejects.toThrow("HTTP rejection 422");
  expect(post).toHaveBeenCalledExactlyOnceWith("/api/v1/query/stream", {
    method: "POST", headers: { "Content-Type": "application/json", Accept: "application/x-ndjson" },
    body: JSON.stringify(payload), signal, redirect: "error",
  });
});
