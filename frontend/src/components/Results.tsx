import { useState, type ReactNode } from "react";
import type { QueryRequest, QueryResult } from "../contracts";
import { buildDiagnostic } from "../experiment/diagnostic";
import type { State } from "../experiment/useExperiment";
import { Inspector, type Tab } from "./Workspace";

function SourceLink({ url, children }: { url: string; children: ReactNode }) {
  let link: URL;
  try { link = new URL(url); } catch { return <span>{children} (link unavailable)</span>; }
  if (!["http:", "https:"].includes(link.protocol) || link.username || link.password)
    return <span>{children} (link unavailable)</span>;
  return <a href={link.href} rel="noopener noreferrer" target="_blank">{children} ↗</a>;
}

export function Overview({ request, result, draft }: { request?: QueryRequest; result?: QueryResult; draft: QueryRequest }) {
  if (!request) return <div className="card">Selected: {draft.protein} · <span className="capitalize">{draft.mode}</span> · No experiment executed yet</div>;
  const resolved = result?.protein.resolved;
  return <div className="card overview"><strong>Executed question:</strong> {result?.question ?? request.question}
    {" · "}<strong>Mode:</strong> {result?.mode ?? request.mode}
    {resolved && <> · <strong>Resolved protein:</strong> {resolved.name} ({resolved.gene}) · {resolved.accession} · <i>{resolved.organism}</i>
      {" · "}<SourceLink url={resolved.url}>UniProt</SourceLink></>}</div>;
}

export function Notices({ result, failure, interrupted, hasPartialText = false }: {
  result?: QueryResult; failure?: string; interrupted: boolean; hasPartialText?: boolean;
}) {
  const notes: string[] = [];
  if (result?.mode === "direct") notes.push("Direct mode uses the language model without external evidence.");
  if (result?.status === "no_evidence") notes.push("No evidence was selected. No answer was generated.");
  if (result?.degradation.active) notes.push("Degraded result: see the recorded events in Metrics.");
  for (const warning of result?.warnings ?? []) {
    const description = warning.code === "token_limit" ? "Generation token limit reached"
      : warning.code === "empty_answer" ? "Generation returned an empty answer" : warning.code;
    notes.push(`${description}${warning.source ? ` · ${warning.source}` : ""}`);
  }
  if (interrupted) notes.push(hasPartialText ? "The answer shown is partial and provisional." : "No final answer was received.");
  return <>{failure && <div role="alert" className="card error">{failure}</div>}
    {notes.length > 0 && <aside className="card notice" aria-labelledby="experiment-notes">
      <h3 id="experiment-notes">Experiment notes</h3>
      <ul>{notes.map((note, i) => <li key={i}>{note}</li>)}</ul>
    </aside>}</>;
}

export function SummaryMetrics({ result, clientElapsed }: { result?: QueryResult; clientElapsed?: number }) {
  const generation = result?.metrics.generation;
  const seconds = (value: number | null | undefined) => value == null ? "Unavailable" : `${value} s`;
  const rate = generation?.tokens_per_second;
  const throughput = rate == null ? "Unavailable"
    : `${rate > 0 && rate < 0.01 ? "<0.01" : rate.toLocaleString("en", { maximumFractionDigits: 2 })} tokens/s`;
  const entries = [
    ["Generation throughput", "Ollama output tokens per second of evaluation, not end-to-end speed",
      generation ? throughput : "Not applicable"],
    ["Pipeline duration", "Excludes preflight", seconds(result?.metrics.pipeline_duration_seconds)],
    ["First token", "From the Ollama client, not browser latency",
      generation ? seconds(generation.time_to_first_token_seconds) : "Not applicable"],
    ["Generated tokens", "Ollama output evaluation count", generation ? generation.eval_count ?? "Unavailable" : "Not applicable"],
    ["Structured evidence", "Selected annotations", result?.retrieval.structured.length],
    ["Documentary evidence", "Selected passages", result?.retrieval.documentary.length],
  ] as const;
  return <dl className="card stats">{entries.map(([label, explanation, value]) => <div key={label} title={explanation}>
    <dt>{label}</dt><dd>{result ? value : "—"}</dd></div>)}{clientElapsed != null &&
      <div title="Browser submission to locally observed end"><dt>Client elapsed time</dt><dd>{clientElapsed.toFixed(2)} s</dd></div>}
  </dl>;
}

function Details({ label, data }: { label: string; data: unknown }) {
  return <details><summary>{label}</summary><pre>{JSON.stringify(data, null, 2)}</pre></details>;
}
function Evidence({ result, documentary }: { result: QueryResult; documentary: boolean }) {
  const refs = new Map(result.references.map(ref => [ref.id, ref]));
  if (documentary) return <>
    <p>Similarity is a semantic ranking score, not scientific confidence.</p>
    {!result.retrieval.documentary.length && <p>No selected documentary passages.</p>}
    {result.retrieval.documentary.map((item, index) => {
      const ref = refs.get(item.reference_id);
      return <section className="evidence" key={index}><h4>[{item.reference_id}] {ref?.source === "Europe PMC" && ref.title || "Title unavailable"}</h4>
        <p className="verbatim">{item.text}</p><p>Similarity: {item.score}</p>
        {ref?.source === "Europe PMC" && <>
          <p>{[ref.authors, ref.year].filter(Boolean).join(" · ")}</p>
          <p><SourceLink url={ref.url}>{ref.source}: {ref.identifier}</SourceLink> · {ref.content_type}</p>
          <p>{Object.entries(ref.identifiers).filter(([,v]) => v).map(([k,v]) => `${k.toUpperCase()}: ${v}`).join(" · ")}</p>
          {ref.doi && !ref.identifiers.doi && <p>DOI: {ref.doi}</p>}
          {ref.source_records.map((record,i) => <p key={i}><SourceLink url={record.url}>{record.source}: {record.identifier}</SourceLink></p>)}
          <Details label="Provenance and content selection" data={{ provenance: ref.provenance, records: ref.source_records, selection: ref.content_selection }} />
        </>}</section>;
    })}</>;
  const groups = Object.groupBy(result.retrieval.structured, item => item.category);
  return <>{!result.retrieval.structured.length && <p>No selected UniProt annotations.</p>}
    {Object.entries(groups).map(([category, items]) => <section key={category}><h4>{category}</h4>
      {items?.map((item, index) => {
        const ref = refs.get(item.reference_id);
        return <div className="evidence" key={index}>
          <strong>[{item.reference_id}] {item.field}</strong><p className="verbatim">{item.value}</p>
          {ref && <SourceLink url={ref.url}>{ref.source} {result.protein.resolved?.accession}</SourceLink>}
          <Details label="Evidence and provenance" data={{ evidence: item.evidence, provenance: ref?.provenance }} />
        </div>;
      })}</section>)}</>;
}
function MetricDetails({ result }: { result: QueryResult }) {
  const { metrics } = result;
  const { generation, documentary } = result.configuration;
  const model = result.models.generation;
  const language = { en: "English", fr: "French", auto: "Same as the question" }[generation.language];
  return <><h4>Effective configuration</h4>
    <dl className="effective-config">
      <div><dt>Mode</dt><dd className="capitalize">{result.mode}</dd></div>
      <div><dt>Requested model</dt><dd>{model.requested}</dd></div>
      <div><dt>Reported model</dt><dd>{metrics.generation ? model.reported ?? "Unavailable" : "Not applicable"}</dd></div>
      <div><dt>Language instruction</dt><dd>{language} (not guaranteed)</dd></div>
      <div><dt>Max tokens (num_predict)</dt><dd>{generation.num_predict}</dd></div>
      {documentary ? <>
        <div><dt>Publication limit</dt><dd>{documentary.limit}</dd></div>
        <div><dt>Top passages (top_k)</dt><dd>{documentary.top_k}</dd></div>
        <div><dt>Document content</dt><dd>{documentary.abstracts_only ? "Abstracts only" : "Full text preferred"}</dd></div>
      </> : <div><dt>Documentary options</dt><dd>Not applicable</dd></div>}
    </dl>
    <Details label="Full configuration (JSON)" data={result.configuration} />
    <h4>Measurements</h4>
    <p>Stage durations are inclusive and can overlap. Times are in seconds. Null means no measurement.</p>
    <p>Maximum observed RSS from snapshots of the current Python process: {metrics.memory.python_rss_max_observed_bytes == null
      ? "Unavailable" : `${metrics.memory.python_rss_max_observed_bytes} bytes`}. This excludes Ollama and GPU memory.</p>
    <Details label="Models and embedding provenance" data={result.models} />
    <Details label="Pipeline, stages, generation and cache" data={metrics} />
    <Details label="Retrieval statistics, operations and omissions" data={{ statistics: result.retrieval.statistics,
      operations: result.retrieval.operations, omissions: result.retrieval.omissions, deduplication: result.retrieval.deduplication }} />
    <Details label="Degradation and warnings" data={{ degradation: result.degradation, warnings: result.warnings }} /></>;
}
function panel(tab: Tab, result: QueryResult) {
  switch (tab) {
    case "Structured knowledge": return <Evidence result={result} documentary={false} />;
    case "Documents": return <Evidence result={result} documentary />;
    case "Context & prompt": return <><h4>Context</h4><pre>{result.context ?? "No context used."}</pre>
      <h4>Exact prompt</h4><pre>{result.prompt ?? "No prompt used."}</pre></>;
    case "Metrics": return <MetricDetails result={result} />;
  }
}
function download(data: unknown, filename: string) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}
export function ResultInspector({ result, state }: { result?: QueryResult; state?: State }) {
  const [failedExport, setFailedExport] = useState<State["end"]>();
  if (result) return <Inspector download={() => download(result, `bionoesis-${result.experiment_id}.json`)}>
    {tab => panel(tab, result)}
  </Inspector>;
  if (!state?.end) return <Inspector />;
  function exportDiagnostic() {
    try {
      const data = state && buildDiagnostic(state);
      if (!data) return;
      const id = data.server.experiment_id;
      download(data, `bionoesis-diagnostic${id ? `-${id}` : ""}.json`);
      setFailedExport(undefined);
    } catch { setFailedExport(state?.end); }
  }
  return <><Inspector diagnostic download={exportDiagnostic} />
    {failedExport === state.end && <p role="alert">Could not prepare a valid diagnostic export.</p>}
  </>;
}
