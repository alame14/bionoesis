import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { queryResult, type Mode } from "../src/contracts";
import { Notices, Overview, ResultInspector, SummaryMetrics } from "../src/components/Results";
import { Header } from "../src/components/Workspace";
import { GeneratedAnswer } from "../src/components/GeneratedAnswer";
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

test("throughput distinguishes a measurement, zero, missing data and no generation", () => {
  const result = sample("direct");
  const { rerender } = render(<SummaryMetrics />);
  const value = () => screen.getByText("Generation throughput").nextElementSibling;
  expect(value()).toHaveTextContent(/^—$/);
  for (const [rate, label] of [[5.752820311, "5.75 tokens/s"], [0.001, "<0.01 tokens/s"],
    [0, "0 tokens/s"], [null, "Unavailable"]] as const) {
    result.metrics.generation!.tokens_per_second = rate;
    rerender(<SummaryMetrics result={result} />);
    expect(value()?.textContent).toBe(label);
  }
  const noEvidence = queryResult.parse({ ...sample("document"), status: "no_evidence", answer: null, prompt: null,
    context: null, retrieval: direct.retrieval, metrics: { ...direct.metrics, generation: null } });
  rerender(<SummaryMetrics result={noEvidence} />);
  expect(value()?.textContent).toBe("Not applicable");
});

test("configuration reads executed settings and summarizes documentary applicability", () => {
  const result = sample("graph");
  result.configuration.generation.language = "fr";
  result.configuration.generation.num_predict = 96;
  result.models.generation = { requested: "selected-model", reported: "reported-model" };
  const { rerender } = render(<ResultInspector result={result}/>);
  fireEvent.click(screen.getByRole("tab", { name: "Metrics" }));
  const value = (label: string) => screen.getByText(label).nextElementSibling;
  expect(value("Requested model")).toHaveTextContent("selected-model");
  expect(value("Reported model")).toHaveTextContent("reported-model");
  expect(value("Language instruction")).toHaveTextContent("French (not guaranteed)");
  expect(value("Max tokens (num_predict)")).toHaveTextContent("96");
  expect(value("Documentary options")).toHaveTextContent("Not applicable");
  result.mode = "hybrid";
  result.configuration.documentary = { limit: 3, top_k: 2, abstracts_only: true, timeout_seconds: 30, chunk_size_characters: 500 };
  rerender(<ResultInspector result={result}/>);
  expect(value("Publication limit")).toHaveTextContent("3");
  expect(value("Top passages (top_k)")).toHaveTextContent("2");
  expect(value("Document content")).toHaveTextContent("Abstracts only");
  result.configuration.documentary.abstracts_only = false;
  rerender(<ResultInspector result={result}/>);
  expect(value("Document content")).toHaveTextContent("Full text preferred");
});

const markdown = "## Final\n\n**Emphasis** and `code`\n\n- item\n\n![remote image](https://example.test/image)\n";
test("keeps provisional fragments plain and formats only the final answer", () => {
  const fragment = "## Final\n\n**Emph";
  const { container, rerender } = render(<GeneratedAnswer finalAnswer={undefined} provisionalText={fragment}/>);
  expect(container.textContent).toBe(fragment);
  expect(container.querySelector("h2, strong")).toBeNull();
  rerender(<GeneratedAnswer finalAnswer={markdown} provisionalText={fragment}/>);
  expect(screen.getByRole("heading", { name: "Final" })).toBeVisible();
  expect(container.querySelector("strong")).toHaveTextContent("Emphasis");
  expect(container.querySelector("code")).toHaveTextContent("code");
  expect(screen.getByRole("listitem")).toHaveTextContent("item");
  expect(screen.queryByRole("img")).not.toBeInTheDocument();
  rerender(<GeneratedAnswer finalAnswer="" provisionalText={fragment}/>);
  expect(container.textContent).toBe("");
  rerender(<GeneratedAnswer finalAnswer={null} provisionalText={fragment}/>);
  expect(container).toBeEmptyDOMElement();
});

test("renders no raw HTML, embedded resources or ambiguous links in generated Markdown", () => {
  const answer = [
    "[HTTPS](https://example.test/path) [HTTP](http://example.test/)",
    "[Script](java&#x73;cript:alert(1)) [Data](data:text/html,test) [Mail](mailto:hello@example.test)",
    "[Relative](/path) [Protocol-relative](//example.test/path) [Fragment](#section) [Malformed](https:/example.test)",
    "[Credentials](https://user:pass@example.test/) [Empty userinfo](https://@example.test/) [Invalid host](https://%zz/)",
    "![external](https://example.test/pixel) ![relative](/pixel) ![data](data:image/png;base64,xxxx)",
    '<img src="https://example.test/pixel" onerror="alert(1)"><script>alert(1)</script><iframe src="https://example.test"></iframe>',
  ].join("\n\n");
  const { container } = render(<GeneratedAnswer finalAnswer={answer} provisionalText=""/>);
  expect(container.querySelector("img, script, iframe, [src]")).toBeNull();
  for (const label of ["Credentials", "Relative"]) {
    expect(screen.getByText(new RegExp(`\\b${label}\\b`))).toBeVisible();
    expect(screen.queryByRole("link", { name: new RegExp(`^${label}$`) })).not.toBeInTheDocument();
  }
  expect(screen.getAllByRole("link")).toHaveLength(2);
  for (const [name, url] of [["HTTPS", "https://example.test/path"], ["HTTP", "http://example.test/"]]) {
    const link = screen.getByRole("link", { name });
    expect(link).toHaveAttribute("href", url);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  }
});

afterEach(() => vi.restoreAllMocks());
test.each([
  ["completed", direct.answer], ["completed", markdown], ["no_evidence", null],
] as const)("download of %s (answer %j) is exactly the projected public result", async (status, answer) => {
  const result = queryResult.parse({ ...direct, external_requests: ["private"], configuration: { ...direct.configuration,
    generation: { ...direct.configuration.generation, endpoint: "private" } } });
  if (status === "no_evidence") {
    Object.assign(result, { status, mode: "document", answer: null, context: null, prompt: null });
    result.metrics.generation = null;
  } else {
    result.answer = answer;
  }
  const capture = vi.fn(() => "blob:test");
  Object.defineProperties(URL, { createObjectURL: { configurable: true, value: capture },
    revokeObjectURL: { configurable: true, value: vi.fn() } });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  render(<><GeneratedAnswer finalAnswer={result.answer} provisionalText="" /><ResultInspector result={result}/></>);
  fireEvent.click(screen.getByRole("button", { name: "Download JSON" }));
  const blob = (capture.mock.calls as unknown as [Blob][])[0][0];
  const reader = new FileReader();
  const text = new Promise<string>(resolve => { reader.onload = () => resolve(String(reader.result)); });
  reader.readAsText(blob);
  const serialized = await text;
  expect(JSON.parse(serialized)).toEqual(status === "completed" ? { ...direct, answer } : queryResult.parse(result));
  expect(serialized).toBe(JSON.stringify(result, null, 2));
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
