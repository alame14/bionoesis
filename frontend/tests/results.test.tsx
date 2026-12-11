import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { queryResult, type Mode } from "../src/contracts";
import { Notices, Overview, ResultInspector, SummaryMetrics } from "../src/components/Results";
import { Header } from "../src/components/Workspace";
import { initial } from "../src/components/ExperimentForm";
import direct from "./fixtures/direct.json";
import cases from "./fixtures/contract-cases.json";

test.each(cases)("agrees with Pydantic on $path = $value", ({ path, value, valid }) => {
  const data = structuredClone(direct);
  let node: Record<string, unknown> = data;
  for (const key of path.slice(0,-1)) node = node[key] as Record<string, unknown>;
  node[path.at(-1)!] = value;
  expect(queryResult.safeParse(data).success).toBe(valid);
});
function sample(mode: Mode) {
  const data = queryResult.parse(direct);
  data.mode = mode;
  if (mode === "graph" || mode === "hybrid") {
    data.protein.resolved = { accession: "test", name: "Synthetic name", gene: "TEST", organism: "Synthetic organism",
      reviewed: false, url: "https://www.uniprot.org/" };
    data.retrieval.structured.push({ reference_id: "G", field: "function", category: "Function", value: "<b>annotation</b>", evidence: [] });
    data.references.push({ id: "G", field: "function", source: "UniProt", url: "https://www.uniprot.org/", provenance: [] });
  }
  if (mode === "document" || mode === "hybrid") {
    data.retrieval.documentary.push({ reference_id: "D", text: "First\nsecond", score: 0 });
    data.references.push({ id: "D", url: "javascript:alert(1)", source: "Europe PMC", identifier: "id", title: null,
      authors: null, year: null, doi: null, provenance: [], identifiers: {}, source_records: [], content_type: "abstract",
      content_selection: { requested: "abstract", selected: "abstract", reason: "Synthetic" } });
  }
  return queryResult.parse(data);
}
test.each(["direct","document","graph","hybrid"] as const)("inspects selected evidence in %s", mode => {
  const result = sample(mode);
  render(<><Overview request={initial} draft={{ ...initial, question: "New draft" }} result={result}/>
    <SummaryMetrics result={result}/><ResultInspector result={result}/></>);
  expect(screen.queryByText("New draft")).toBeNull();
  if (mode === "hybrid" || mode === "graph") expect(screen.getByText("<b>annotation</b>")).toBeVisible();
  else expect(screen.getByText("No selected UniProt annotations.")).toBeVisible();
  fireEvent.click(screen.getByRole("tab", { name: "Documents" }));
  if (mode === "hybrid" || mode === "document") {
    expect(screen.getByText("First second").textContent).toBe("First\nsecond");
    expect(screen.queryByRole("link", { name: /Europe PMC/ })).toBeNull();
    expect(screen.getByText("Similarity: 0")).toBeVisible();
  }
  fireEvent.keyDown(screen.getByRole("tab", { name: "Documents" }), { key: "ArrowRight" });
  expect(screen.getByText("Synthetic prompt").textContent).toBe(direct.prompt);
  fireEvent.click(screen.getByRole("tab", { name: "Metrics" }));
  expect(screen.getByText(/Maximum observed RSS/)).toHaveTextContent("Unavailable");
});
test("no evidence is exportable; empty generation and degraded results have distinct notes", () => {
  const result = sample("document");
  Object.assign(result, { status: "no_evidence", answer: null, prompt: null });
  result.metrics.generation = null; result.retrieval.documentary = [];
  const { rerender } = render(<><Notices result={queryResult.parse(result)} interrupted={false}/><ResultInspector result={result}/></>);
  expect(screen.getByText(/No evidence was selected/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Download JSON" })).toBeEnabled();
  const empty = sample("direct");
  empty.answer = ""; empty.warnings = [{ code: "empty_answer" }, { code: "token_limit" }];
  empty.degradation = { active: true, events: [{ kind: "cache_unavailable", source: null,
    operation_id: null, reason: null, fetched_at: null, age_seconds: null }] };
  rerender(<Notices result={queryResult.parse(empty)} interrupted={false}/>);
  expect(screen.getByText(/empty answer/)).toBeVisible();
  expect(screen.getByText(/token limit/)).toBeVisible();
  expect(screen.getByText(/Degraded result/)).toBeVisible();
});
afterEach(() => vi.restoreAllMocks());
test.each(["completed", "no_evidence"] as const)("download of %s is exactly the projected public result", async status => {
  const result = queryResult.parse({ ...direct, external_requests: ["private"], configuration: { ...direct.configuration,
    generation: { ...direct.configuration.generation, endpoint: "private" } } });
  if (status === "no_evidence") {
    Object.assign(result, { status, mode: "document", answer: null, context: null, prompt: null });
    result.metrics.generation = null;
  }
  const capture = vi.fn(() => "blob:test");
  Object.defineProperties(URL, { createObjectURL: { configurable: true, value: capture },
    revokeObjectURL: { configurable: true, value: vi.fn() } });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  render(<ResultInspector result={result}/>);
  fireEvent.click(screen.getByRole("button", { name: "Download JSON" }));
  const blob = (capture.mock.calls as unknown as [Blob][])[0][0];
  const reader = new FileReader();
  const text = new Promise<string>(resolve => { reader.onload = () => resolve(String(reader.result)); });
  reader.readAsText(blob);
  expect(JSON.parse(await text)).toEqual(status === "completed" ? direct : queryResult.parse(result));
});

test("GitHub, UniProt and publication links keep the experiment tab open without a referrer", () => {
  const result = sample("hybrid");
  const publication = result.references.find(item => item.source === "Europe PMC")!;
  publication.url = "https://europepmc.org/article/MED/1";
  render(<><Header status="API available"/><Overview request={initial} draft={initial} result={result}/>
    <ResultInspector result={result}/></>);
  fireEvent.click(screen.getByRole("tab", { name: "Documents" }));
  for (const name of [/GitHub/, /UniProt/, /Europe PMC/]) {
    const link = screen.getByRole("link", { name });
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  }
});
