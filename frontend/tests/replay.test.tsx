import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { ReplayApp } from "../src/components/ReplayApp";
import { queryResult, type Mode, type StreamEvent } from "../src/contracts";
import { createReplaySource } from "../src/providers/replay";
import direct from "./fixtures/direct.json";

const base = new URL("/bionoesis/", location.href);
const root = new URL("replay/", base).href;
const configuration = { protein: direct.protein.input, question: direct.question, mode: "direct" as const,
  model: direct.models.generation.requested, language: "en" as const, max_tokens: 128 };
const archived = { ...direct, answer: "  **Archive**\n\né🧬 e\u0301\n  " };
const documentarySettings = { limit: 3, top_k: 2, abstracts_only: true, timeout_seconds: 30, chunk_size_characters: 500 };
const entry = { experiment_id: direct.experiment_id, timestamp: direct.timestamp, configuration, stream: true,
  software_version: null, provenance: "Synthetic evidence for a test only", licensed_excerpts_omitted: false };
const manifest = { format: "bionoesis.replay", format_version: "1.0", experiments: [entry] };
const resultUrl = (id = entry.experiment_id) => `${root}${id}.json`;
const signal = () => new AbortController().signal;

function evidenceArchive(mode: Mode, structuredId?: string, documentaryId?: string) {
  const config = { ...configuration, mode, ...(mode === "document" || mode === "hybrid"
    ? { limit: 3, top_k: 2, abstracts_only: true } : {}) };
  const uniProt = { id: "G", source: "UniProt", field: "function", url: "https://example.test/g", provenance: [] };
  const europePmc = { id: "D", source: "Europe PMC", url: "https://example.test/d", identifier: "Synthetic identifier",
    title: null, authors: null, year: null, doi: null, content_type: "abstract", provenance: [], identifiers: {}, source_records: [],
    content_selection: { requested: "abstract", selected: "abstract", reason: "Synthetic" } };
  const data = {
    ...archived, mode,
    configuration: { ...archived.configuration,
      structured: mode === "graph" || mode === "hybrid" ? { timeout_seconds: 30 } : null,
      documentary: mode === "document" || mode === "hybrid" ? documentarySettings : null },
    retrieval: { ...archived.retrieval,
      structured: structuredId ? [{ reference_id: structuredId, category: "Function", field: "function", value: "Synthetic", evidence: [] }] : [],
      documentary: documentaryId ? [{ reference_id: documentaryId, text: "Synthetic", score: 0.5 }] : [] },
    references: [uniProt, europePmc].filter(ref => ref.id === structuredId || ref.id === documentaryId),
  };
  return { config, data, catalogue: { ...manifest, experiments: [{ ...entry, configuration: config }] } };
}

function invalidUtf8(value: unknown) {
  const json = JSON.stringify(value);
  const bytes = new TextEncoder().encode(json);
  const marker = bytes.indexOf(0x7e);
  if (marker === -1) throw new Error("Missing byte marker in synthetic fixture");
  bytes[marker] = 0x80; // An isolated continuation byte inside a JSON string.
  return new Response(bytes);
}

function installFetch(
  catalogue: unknown = manifest,
  result: (url: string, options: RequestInit) => Response | Promise<Response> = () => Response.json(archived),
) {
  const fetch = vi.fn(async (url: string, options: RequestInit) => {
    if (url === `${root}manifest.json`) return catalogue instanceof Response ? catalogue : Response.json(catalogue);
    if (url.startsWith(root) && url.endsWith(".json")) return result(url, options);
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

test("plays exactly the archived text and metrics in eight local seconds under the deployment prefix", async () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-02-15T00:00:00Z"));
  const fetch = installFetch();
  const source = createReplaySource(base);
  const [recording] = await source.loadCatalogue(signal());
  const events: StreamEvent[] = [];
  let complete = false;
  const play = (async () => {
    for await (const event of source.forExperiment(recording).execute(configuration, signal())) events.push(event);
    complete = true;
  })();
  await vi.advanceTimersByTimeAsync(0);
  expect(events.map(event => event.type)).toEqual(["started"]);
  await vi.advanceTimersByTimeAsync(3000);
  const prefix = events.flatMap(event => event.type === "chunk" ? [event.data.text] : []).join("");
  expect(prefix.length).toBeGreaterThan(0);
  expect(prefix.length).toBeLessThan(archived.answer.length);
  expect(archived.answer.startsWith(prefix)).toBe(true);
  await vi.advanceTimersByTimeAsync(4999);
  expect(complete).toBe(false);
  await vi.advanceTimersByTimeAsync(1);
  await play;
  expect(events.map(event => event.sequence)).toEqual(events.map((_, i) => i + 1));
  expect(events.every(event => event.experiment_id === entry.experiment_id)).toBe(true);
  expect(events.some(event => event.type === "progress")).toBe(false);
  expect(events.flatMap(event => event.type === "chunk" ? [event.data.text] : []).join("")).toBe(archived.answer);
  expect(events.at(-1)).toMatchObject({ type: "completed", timestamp: "2026-02-15T00:00:08.000Z",
    data: { delivery: { provider: "replay" }, result: archived } });
  expect(events.at(-1)?.data).toEqual({ api_version: "1", delivery: { provider: "replay" }, result: archived });
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([`${root}manifest.json`, resultUrl()]);
  expect(fetch.mock.calls.every(([, options]) => options.mode === "same-origin" && options.credentials === "omit"
    && options.redirect === "error" && options.signal instanceof AbortSignal)).toBe(true);
});

test.each([
  { ...manifest, format_version: "2.0" },
  { ...manifest, experiments: [] },
  { ...manifest, experiments: [entry, entry] },
  { ...manifest, experiments: [{ ...entry, experiment_id: "../secret" }] },
  { ...manifest, experiments: [{ ...entry, path: "https://example.test/recording.json" }] },
  { ...manifest, experiments: [{ ...entry, licensed_excerpts_omitted: "true" }] },
  { ...manifest, experiments: [{ ...entry, configuration: { ...configuration, limit: 3 } }] },
  { ...manifest, experiments: [{ ...entry, configuration: { ...configuration, mode: "document" } }] },
])("rejects a malformed catalogue before requesting any results (%#)", async data => {
  const fetch = installFetch(data);
  await expect(createReplaySource(base).loadCatalogue(signal())).rejects.toThrow("Replay catalogue is invalid");
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([`${root}manifest.json`]);
});

test("rejects an external base, and does not fetch for a changed configuration", async () => {
  const fetch = installFetch();
  expect(() => createReplaySource(new URL("https://example.test/"))).toThrow("same-origin");
  const source = createReplaySource(base);
  const [recording] = await source.loadCatalogue(signal());
  await expect(source.forExperiment(recording).execute({ ...configuration, max_tokens: 512 }, signal())[Symbol.asyncIterator]().next())
    .rejects.toThrow("Replay requires a recorded configuration");
  expect(fetch).toHaveBeenCalledTimes(1);
});

test.each([
  { ...archived, schema_version: "2.0" },
  { ...archived, experiment_id: "4410885b-1ac2-438f-a139-8356b0f7342c" },
  { ...archived, timestamp: "2026-03-01T00:00:00+00:00" },
  { ...archived, mode: "graph" },
  { ...archived, question: "Different synthetic question?" },
  { ...archived, configuration: { ...archived.configuration, generation: { ...archived.configuration.generation, num_predict: 64 } } },
  { ...archived, models: { ...archived.models, generation: { ...archived.models.generation, requested: "other" } } },
])("rejects an incompatible result without yielding any event (%#)", async data => {
  installFetch(manifest, () => Response.json(data));
  const source = createReplaySource(base);
  const [recording] = await source.loadCatalogue(signal());
  await expect(source.forExperiment(recording).execute(configuration, signal())[Symbol.asyncIterator]().next())
    .rejects.toThrow("Recorded experiment is invalid or does not match the catalogue");
});

test.each([
  ["direct", "G", undefined],
  ["direct", undefined, "D"],
  ["graph", "G", "D"],
  ["document", "G", "D"],
  ["hybrid", "D", undefined],
  ["hybrid", undefined, "G"],
] as const)("rejects a mode or source contradiction before the first event (%s, %s, %s)", async (mode, structuredId, documentaryId) => {
  const { config, data, catalogue } = evidenceArchive(mode, structuredId, documentaryId);
  expect(queryResult.safeParse(data).success).toBe(true);
  installFetch(catalogue, () => Response.json(data));
  const source = createReplaySource(base);
  const [recording] = await source.loadCatalogue(signal());
  await expect(source.forExperiment(recording).execute(config, signal())[Symbol.asyncIterator]().next())
    .rejects.toThrow("Recorded experiment is invalid or does not match the catalogue");
});

test.each([
  ["graph", "G", undefined],
  ["hybrid", "G", "D"],
  ["hybrid", "G", undefined],
  ["hybrid", undefined, "D"],
] as const)("plays coherent evidence without requiring both kinds in Hybrid (%s, %s, %s)", async (mode, structuredId, documentaryId) => {
  vi.useFakeTimers();
  const { config, data, catalogue } = evidenceArchive(mode, structuredId, documentaryId);
  installFetch(catalogue, () => Response.json(data));
  const source = createReplaySource(base);
  const [recording] = await source.loadCatalogue(signal());
  const events: StreamEvent[] = [];
  const playback = (async () => {
    for await (const event of source.forExperiment(recording).execute(config, signal())) events.push(event);
  })();
  await vi.advanceTimersByTimeAsync(8000);
  await playback;
  expect(events.at(-1)?.data).toEqual({ api_version: "1", delivery: { provider: "replay" }, result: data });
});

test("rejects malformed UTF-8 in the answer before the first event and shows a local error", async () => {
  installFetch(manifest, () => invalidUtf8({ ...archived, answer: "Synthetic ~ answer" }));
  const source = createReplaySource(base);
  const [recording] = await source.loadCatalogue(signal());
  await expect(source.forExperiment(recording).execute(configuration, signal())[Symbol.asyncIterator]().next())
    .rejects.toThrow("Recorded experiment contains invalid JSON or invalid UTF-8");
  await act(async () => { render(<ReplayApp source={source} />); });
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Play recording" })); });
  expect(screen.getByRole("alert")).toHaveTextContent("Recorded experiment contains invalid JSON or invalid UTF-8");
  expect(screen.getByRole("button", { name: "Download JSON" })).toBeDisabled();
});

test("rejects malformed UTF-8 in the manifest without requesting an archive", async () => {
  const fetch = installFetch(invalidUtf8({ ...manifest, experiments: [{ ...entry, provenance: "Synthetic ~ provenance" }] }));
  await expect(createReplaySource(base).loadCatalogue(signal())).rejects.toThrow("Replay catalogue contains invalid JSON or invalid UTF-8");
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([`${root}manifest.json`]);
});

test("keeps the abort reason when the archive body finishes after cancellation", async () => {
  const response = Response.json(archived);
  const controller = new AbortController();
  let bodyStarted!: () => void;
  let resolveBody!: (body: ArrayBuffer) => void;
  const reading = new Promise<void>(resolve => { bodyStarted = resolve; });
  vi.spyOn(response, "arrayBuffer").mockImplementation(() => new Promise(resolve => {
    resolveBody = resolve;
    bodyStarted();
  }));
  installFetch(manifest, () => response);
  const source = createReplaySource(base);
  const [recording] = await source.loadCatalogue(signal());
  const next = source.forExperiment(recording).execute(configuration, controller.signal)[Symbol.asyncIterator]().next();
  await reading;
  controller.abort();
  resolveBody(new TextEncoder().encode(JSON.stringify(archived)).buffer);
  await expect(next).rejects.toBe(controller.signal.reason);
});

test.each([404, 200])("shows a catalogue loading or parsing error (HTTP %i) without API fallback", async status => {
  const fetch = installFetch(new Response("not JSON", { status }));
  await act(async () => { render(<ReplayApp source={createReplaySource(base)} />); });
  expect(screen.getByRole("alert")).toHaveTextContent(status === 404 ? "could not be loaded" : "contains invalid JSON");
  expect(screen.queryByRole("button", { name: "Play recording" })).not.toBeInTheDocument();
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([`${root}manifest.json`]);
});

test("aborts an unfinished catalogue load on unmount", async () => {
  let resolve!: (response: Response) => void;
  const fetch = vi.fn((_url: string, init: RequestInit) => {
    expect(init.signal?.aborted).toBe(false);
    return new Promise<Response>(done => { resolve = done; });
  });
  vi.stubGlobal("fetch", fetch);
  const { unmount } = render(<ReplayApp source={createReplaySource(base)} />);
  unmount();
  expect(fetch.mock.calls[0][1].signal?.aborted).toBe(true);
  await act(async () => { resolve(Response.json(manifest)); });
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([`${root}manifest.json`]);
});

test("labels the affected recording and explains omissions before and after playback", async () => {
  vi.useFakeTimers();
  const affected = { ...entry, licensed_excerpts_omitted: true };
  const unaffected = { ...entry, experiment_id: "4410885b-1ac2-438f-a139-8356b0f7342c" };
  const fetch = installFetch({ ...manifest, experiments: [unaffected, affected] });
  await act(async () => { render(<ReplayApp source={createReplaySource(base)} />); });
  const selector = screen.getByRole("combobox", { name: "Recorded experiment" });
  const notice = /Some excerpts were removed for source licensing reasons/;
  expect(screen.queryByText(notice)).not.toBeInTheDocument();
  const attributions = screen.getByRole("link", { name: "Source attributions and licences" });
  expect(attributions).toHaveAttribute("href", `${root}ATTRIBUTIONS.md`);
  expect(attributions).toHaveAttribute("target", "_blank");
  expect(attributions).toHaveAttribute("rel", "noopener noreferrer");
  expect(screen.getByRole("option", { name: /Excerpts omitted/ })).toHaveValue(affected.experiment_id);
  fireEvent.change(selector, { target: { value: affected.experiment_id } });
  expect(screen.getByText(notice)).toHaveTextContent("All measurements, including prompt and context counts, are original.");
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([`${root}manifest.json`]);
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Play recording" })); });
  await act(async () => vi.advanceTimersByTimeAsync(8000));
  expect(screen.getByText("Completed")).toBeVisible();
  expect(screen.getByText(notice)).toBeVisible();
});

test("a missing recording leaves playback retryable without a server diagnostic", async () => {
  installFetch(manifest, () => new Response(null, { status: 404 }));
  await act(async () => { render(<ReplayApp source={createReplaySource(base)} />); });
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Play recording" })); });
  expect(screen.getByRole("alert")).toHaveTextContent("Recorded experiment could not be loaded");
  expect(screen.getByRole("button", { name: "Play recording" })).toBeEnabled();
  expect(screen.getByRole("button", { name: "Download JSON" })).toBeDisabled();
  expect(screen.queryByRole("button", { name: /diagnostic/i })).not.toBeInTheDocument();
});

test("stops a pending read or a partial playback, relaunches from zero and exports only the original result", async () => {
  vi.useFakeTimers();
  let resolveFirst!: (response: Response) => void;
  const pending = new Promise<Response>(resolve => { resolveFirst = resolve; });
  let reads = 0;
  const fetch = installFetch(manifest, () => ++reads === 1 ? pending : Response.json(archived));
  const { container } = render(<ReplayApp source={createReplaySource(base)} />);
  await act(async () => {});
  const answer = () => screen.getByRole("heading", { name: "Generated answer" }).parentElement!;
  const play = async () => act(async () => { fireEvent.click(screen.getByRole("button", { name: "Play recording" })); });
  const stop = () => fireEvent.click(screen.getByRole("button", { name: "Stop playback" }));
  const advance = async (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));
  const select = screen.getByRole("combobox", { name: "Recorded experiment" });
  expect(select).toHaveValue(entry.experiment_id);
  expect(screen.getByText("Synthetic evidence for a test only")).toBeVisible();
  expect(screen.getByText("Unknown")).toBeVisible();
  expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  await play();
  expect(select).toBeDisabled();
  stop();
  expect(fetch.mock.calls[1][1].signal?.aborted).toBe(true);
  expect(screen.getByText("Cancelled locally")).toBeVisible();
  await play();
  await act(async () => { resolveFirst(Response.json({ ...archived, answer: "stale terminal" })); });
  await advance(3000);
  expect(answer().querySelector(".verbatim")?.textContent?.length).toBeGreaterThan(0);
  expect(answer()).not.toHaveTextContent("stale terminal");
  stop();
  expect(fetch.mock.calls[2][1].signal?.aborted).toBe(true);
  await advance(9000);
  expect(screen.getByText("The answer shown is partial and provisional.")).toBeVisible();
  expect(screen.getByRole("button", { name: "Download JSON" })).toBeDisabled();
  expect(screen.queryByRole("button", { name: /diagnostic/i })).not.toBeInTheDocument();
  await play();
  expect(answer().querySelector(".verbatim")?.textContent).toBe("");
  await advance(8000);
  expect(within(answer()).getByText("Archive").tagName).toBe("STRONG");
  expect(screen.getByText("Original experiment metrics")).toBeVisible();
  expect(screen.getByText("1.2 s")).toBeVisible();
  expect(screen.getByText("4 tokens/s")).toBeVisible();
  expect(container).not.toHaveTextContent("Execution details");
  expect(screen.queryByText("Client elapsed time")).not.toBeInTheDocument();
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([`${root}manifest.json`, resultUrl(), resultUrl(), resultUrl()]);

  vi.useRealTimers();
  const capture = vi.fn<(blob: Blob) => string>(() => "blob:replay-test");
  const NativeURL = URL;
  vi.stubGlobal("URL", class extends NativeURL { static createObjectURL = capture; static revokeObjectURL = vi.fn(); });
  const link = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  fireEvent.click(screen.getByRole("button", { name: "Download JSON" }));
  expect(link.mock.instances[0]).toHaveAttribute("download", `bionoesis-${entry.experiment_id}.json`);
  const reader = new FileReader();
  const exported = new Promise(resolve => { reader.onload = () => resolve(reader.result); });
  reader.readAsText(capture.mock.calls[0][0]);
  expect(JSON.parse(String(await exported))).toEqual(archived);
});

test("selects a recorded documentary no-evidence result with no invented answer or generation metrics", async () => {
  vi.useFakeTimers();
  const config = { ...configuration, mode: "document" as const, limit: 3, top_k: 2, abstracts_only: true };
  const other = { ...entry, experiment_id: "4410885b-1ac2-438f-a139-8356b0f7342c", configuration: config, provenance: null };
  const noEvidence = { ...archived, experiment_id: other.experiment_id, mode: config.mode, status: "no_evidence",
    answer: null, context: null, prompt: null, configuration: { ...archived.configuration, documentary: documentarySettings },
    metrics: { ...archived.metrics, generation: null } };
  const fetch = installFetch({ ...manifest, experiments: [entry, other] }, () => Response.json(noEvidence));
  await act(async () => { render(<ReplayApp source={createReplaySource(base)} />); });
  fireEvent.change(screen.getByRole("combobox", { name: "Recorded experiment" }), { target: { value: other.experiment_id } });
  expect(screen.getAllByText("Unknown")).toHaveLength(2);
  expect(screen.getByText("Abstracts only")).toBeVisible();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Play recording" })); });
  await act(async () => vi.advanceTimersByTimeAsync(8000));
  expect(screen.getByText("No evidence was selected. No answer was generated.")).toBeVisible();
  expect(screen.getByText("Generation throughput").nextElementSibling).toHaveTextContent("Not applicable");
  expect(screen.getByRole("button", { name: "Download JSON" })).toBeEnabled();
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([`${root}manifest.json`, resultUrl(other.experiment_id)]);
});
