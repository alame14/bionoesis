import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import App from "../src/App";
import type { Diagnostic } from "../src/experiment/diagnostic";
import fixture from "./fixtures/direct.json";

const caps = {
  api_version: "1", result_schema_version: "1.0", software_version: "test",
  modes: [{ mode: "hybrid", sources: ["UniProt", "Europe PMC"] }], languages: ["en"],
  default_model: "test", allowed_models: ["test"], model_availability: "not_checked",
  max_concurrent_experiments: 1, queue_enabled: false,
  streaming: { available: true, media_type: "application/x-ndjson", events: [] },
  request_schema: {}, parameter_applicability: { limit: ["hybrid"], top_k: ["hybrid"], abstracts_only: ["hybrid"] },
};
const envelope = { experiment_id: fixture.experiment_id, timestamp: fixture.timestamp, event_schema_version: "1.0" };
const started = { ...envelope, type: "started", sequence: 1,
  data: { api_version: "1", mode: "hybrid", result_schema_version: "1.0" } };
const sentinel = "/private/secret-token";
const chunk = { ...envelope, type: "chunk", sequence: 3, data: { text: " Partial é🧬\n" } };
const failed = { ...envelope, type: "error", sequence: 4, data: {
  api_version: "1", experiment_id: fixture.experiment_id, http_status: 504,
  error: { code: "dependency_timeout", message: sentinel, source: "Europe PMC", retryable: true, cause: sentinel,
    details: [{ kind: "value_error", location: ["body", sentinel] }, { kind: sentinel, location: [] }] },
} };
function progress(sequence: number, stage: string, state: "started" | "finished", outcome?: string) {
  return { ...envelope, type: "progress", sequence, data: { stage, state, outcome,
    duration_seconds: outcome ? 60 : undefined } };
}
function provider(rejectHttp = false) {
  let stream!: ReadableStreamDefaultController<Uint8Array>;
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    if (path === "/api/v1/health") return Response.json({ status: "ok", busy: false, version: "test" });
    if (path === "/api/v1/capabilities") return Response.json(caps);
    if (rejectHttp) return Response.json({ ...failed.data, experiment_id: null }, { status: 409 });
    const body = new ReadableStream<Uint8Array>({ start(controller) { stream = controller; } });
    init?.signal?.addEventListener("abort", () => {
      try { stream.error(new Error(sentinel)); } catch { /* The stream already ended. */ }
    }, { once: true });
    return new Response(body, { headers: { "content-type": "application/x-ndjson" } });
  });
  vi.stubGlobal("fetch", fetch);
  return {
    emit(...events: unknown[]) {
      for (const event of events) stream.enqueue(new TextEncoder().encode(JSON.stringify(event) + "\n"));
    },
    emitBytes(...blocks: Uint8Array[]) {
      for (const block of blocks) stream.enqueue(block);
    },
    close: () => stream.close(),
    drop: () => stream.error(new Error(sentinel)),
    posted: () => fetch.mock.calls.find(([path]) => path === "/api/v1/query/stream")?.[1]?.body,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function launch() {
  const view = render(<App />);
  const run = await screen.findByRole("button", { name: "Run experiment" });
  await waitFor(() => expect(run).toBeEnabled());
  fireEvent.click(run);
  return view;
}

async function downloadDiagnostic() {
  const capture = vi.fn(() => "blob:diagnostic");
  Object.defineProperties(URL, { createObjectURL: { configurable: true, value: capture },
    revokeObjectURL: { configurable: true, value: vi.fn() } });
  const clicked = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  fireEvent.click(screen.getByRole("button", { name: "Download diagnostic JSON" }));
  const blob = (capture.mock.calls as unknown as [Blob][])[0][0];
  const reader = new FileReader();
  const text = new Promise<string>(resolve => { reader.onload = () => resolve(String(reader.result)); });
  reader.readAsText(blob);
  const contents = await text;
  const link = clicked.mock.instances.at(-1);
  clicked.mockRestore();
  return { contents, exported: JSON.parse(contents) as Diagnostic, link };
}

test.each([
  ["server_error", "Failed"], ["cancelled_locally", "Cancelled locally"],
  ["transport_interrupted", "Interrupted"], ["missing_terminal", "Interrupted"],
  ["invalid_stream", "Interrupted"], ["http_rejected", "Request rejected"],
] as const)("downloads observed diagnostic for %s", async (reason, status) => {
  const feed = provider(reason === "http_rejected");
  await launch();
  const hasPrefix = reason !== "http_rejected" && reason !== "cancelled_locally";
  if (hasPrefix) {
    await act(async () => feed.emit(started, progress(2, sentinel, "started"), chunk));
    await screen.findByText("Partial é🧬");
    await act(async () => {
      if (reason === "server_error") feed.emit(failed);
      if (reason === "invalid_stream") feed.emit({ ...failed, sequence: 5 });
      if (reason === "transport_interrupted") feed.drop();
      else feed.close();
    });
  } else if (reason === "cancelled_locally") {
    fireEvent.click(screen.getByRole("button", { name: "Stop experiment" }));
  }
  const badge = await screen.findByText(status, { exact: true });
  expect(badge).toHaveClass(`pill-${status === "Failed" ? "error" : status === "Cancelled locally" ? "cancelled" : "interrupted"}`);
  expect(screen.getByText(hasPrefix ? "The answer shown is partial and provisional." : "No final answer was received.")).toBeVisible();
  expect(screen.getByText("Client elapsed time")).toBeVisible();
  if (hasPrefix) {
    fireEvent.click(screen.getByText(/^Execution details/));
    expect(screen.getByText("Unrecognized step")).toBeVisible();
  }
  expect(document.body).not.toHaveTextContent(sentinel);
  fireEvent.change(screen.getByLabelText("Question"), { target: { value: "New draft" } });

  const { contents, exported, link } = await downloadDiagnostic();
  expect(contents).not.toContain(sentinel);
  expect(exported).toMatchObject({
    format: "bionoesis.web-diagnostic", format_version: "1.0", submitted_request: JSON.parse(String(feed.posted())),
    client: { reason, origin: reason === "server_error" || reason === "http_rejected" ? "server" : "client" },
    server: { experiment_id: hasPrefix ? fixture.experiment_id : null, terminal: reason === "server_error" ? "error" : null },
    partial_answer: hasPrefix ? { partial: true, text: chunk.data.text } : null,
  });
  expect(exported.client.elapsed_seconds).toBeGreaterThanOrEqual(0);
  expect(exported).not.toHaveProperty("result");
  expect(exported.events.map((event: { sequence: number }) => event.sequence)).toEqual(
    reason === "server_error" ? [1, 2, 3, 4] : hasPrefix ? [1, 2, 3] : [],
  );
  if (reason === "server_error") {
    expect(exported.server).toMatchObject({ http_status: 200, terminal_http_status: 504, public_error: {
      code: "dependency_timeout", message: null, source: "Europe PMC", retryable: true,
      details: [{ kind: "value_error", location: ["body", "<unknown>"] }],
    } });
  }
  expect(link).toHaveAttribute("download",
    hasPrefix ? `bionoesis-diagnostic-${fixture.experiment_id}.json` : "bionoesis-diagnostic.json");
});

test.each([
  { ending: "invalid line", suffix: [0xc3, 0x28, 0x0a] },
  { ending: "invalid byte on an open stream", suffix: [0xff] },
  { ending: "incomplete UTF-8 at EOF", suffix: [0xf0, 0x9f] },
])("preserves the same diagnostic prefix for any network split: $ending", async ({ ending, suffix }) => {
  const first = chunk.data.text;
  const second = "\n 日本語 e\u0301 🧪  ";
  const records = [started, progress(2, "generation_call", "started"), chunk,
    { ...chunk, sequence: 4, data: { text: second } }];
  const prefix = new TextEncoder().encode(records.map(event => JSON.stringify(event) + "\n").join(""));
  const octets = new Uint8Array([...prefix, ...suffix]);

  async function observe(blocks: Uint8Array[]) {
    const feed = provider();
    const view = await launch();
    await act(async () => {
      feed.emitBytes(...blocks);
      if (ending === "invalid line") feed.close();
    });
    if (ending === "incomplete UTF-8 at EOF") {
      expect(screen.getByText("Running", { exact: true })).toBeVisible();
      await act(async () => feed.close());
    }
    expect(await screen.findByText("Interrupted", { exact: true })).toBeVisible();
    const { exported } = await downloadDiagnostic();
    view.unmount();
    const { client, ...diagnostic } = exported;
    // The browser's two observations have different local clock measurements.
    return { ...diagnostic, reason: client.reason, origin: client.origin };
  }

  const single = await observe([octets]);
  const fragmented = await observe(Array.from(octets, byte => Uint8Array.of(byte)));
  expect(single).toEqual(fragmented);
  expect(single).toMatchObject({
    reason: "invalid_stream", origin: "client",
    server: { experiment_id: fixture.experiment_id, terminal: null },
    partial_answer: { partial: true, text: first + second },
  });
  expect(single.events.map(event => event.type)).toEqual(["started", "progress", "chunk", "chunk"]);
  expect(single.events.slice(2)).toMatchObject([
    { sequence: 3, text: first }, { sequence: 4, text: second },
  ]);
});

test("keeps retrieval active through a timed out attempt, an observed recovery, and a repeated substep", async () => {
  const feed = provider();
  await launch();
  const phase = screen.getByText("Knowledge retrieval");
  const attempt = "document_full_text_requests";
  await act(async () => feed.emit(started, progress(2, "document_retrieval", "started"),
    progress(3, attempt, "started"), progress(4, attempt, "finished", "error_or_interruption")));
  expect(phase).toHaveTextContent("In progress");
  await act(async () => feed.emit(progress(5, attempt, "started"), progress(6, attempt, "finished", "returned"),
    progress(7, attempt, "started"), progress(8, attempt, "finished", "returned")));
  expect(phase).toHaveTextContent("In progress");
  await act(async () => feed.emit(progress(9, "document_retrieval", "finished", "returned")));
  expect(phase).toHaveTextContent("Last step returned");
  expect(screen.getByText(/finished error_or_interruption/)).toBeInTheDocument();
  await act(async () => feed.close());
  expect(screen.getByText("Interrupted", { exact: true })).toBeVisible();
  expect(phase).toHaveTextContent("Last step returned");
});

test("Stop keeps the started ID but never promotes a provisional error before EOF", async () => {
  const feed = provider();
  await launch();
  await act(async () => feed.emit(started, progress(2, "generation_call", "started"), chunk, failed));
  expect(screen.getByText("Running", { exact: true })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Stop experiment" }));
  expect(await screen.findByText("Cancelled locally", { exact: true })).toBeVisible();
  expect(screen.queryByText(/Experiment error 504/)).toBeNull();
  expect(screen.getByText("Generation")).toHaveTextContent("Open when observation ended");
  expect(screen.getByRole("button", { name: "Download diagnostic JSON" })).toBeEnabled();
});
