import { useState } from "react";
import { mode, queryRequest, type Capabilities, type Mode, type QueryRequest } from "../contracts";

const presets = {
  Fibrinolysis: "What is the role of ANXA2 in fibrinolysis?",
  Angiogenesis: "What is the role of ANXA2 in angiogenesis?",
  "Disease associations": "Which diseases are associated with ANXA2?",
  "Drug interactions": "Which drugs or compounds interact with ANXA2?",
  "Biological pathways": "Which biological pathways involve ANXA2?",
};
const descriptions: Record<Mode, string> = {
  direct: "Language model only.", document: "Literature retrieval and semantic search.",
  graph: "Structured UniProt knowledge.", hybrid: "Structured and documentary retrieval.",
};
export const initial: QueryRequest = { protein: "ANXA2", question: presets.Fibrinolysis,
  mode: "hybrid", language: "en", max_tokens: 1024, limit: 10, top_k: 5, abstracts_only: false };

type Props = {
  draft: QueryRequest; change: (draft: QueryRequest) => void; capabilities?: Capabilities;
  ready: boolean; active: boolean; stopping: boolean;
  run: (request: QueryRequest) => void; stop: () => void;
};
export function ExperimentForm({ draft, change, capabilities, ready, active, stopping, run, stop }: Props) {
  const [preset, setPreset] = useState("Fibrinolysis");
  function edit(changes: Partial<QueryRequest>) {
    if ("protein" in changes || "question" in changes) setPreset("");
    change({ ...draft, ...changes });
  }
  function applyPreset(name: string) {
    setPreset(name);
    if (name in presets) change({ ...draft, protein: "ANXA2", question: presets[name as keyof typeof presets] });
  }
  function applies(key: string) {
    return capabilities ? capabilities.parameter_applicability[key]?.includes(draft.mode)
      : draft.mode === "document" || draft.mode === "hybrid";
  }
  const payload = { ...draft };
  for (const key of ["limit", "top_k", "abstracts_only"] as const) if (!applies(key)) delete payload[key];
  const valid = queryRequest.safeParse(payload);
  const modes = capabilities?.modes.map(item => item.mode) ?? mode.options;
  const languages = capabilities?.languages ?? ["en", "fr", "auto"];
  const allowed = modes.includes(draft.mode) && languages.includes(draft.language)
    && (!draft.model || capabilities?.allowed_models.includes(draft.model));
  function numberField(key: "limit" | "top_k" | "max_tokens", label: string, maximum: number) {
    const value = draft[key];
    return <label>{label}<input type="number" required min={1} max={maximum} step={1}
      value={Number.isFinite(value) ? value : ""} onChange={e => edit({ [key]: e.target.valueAsNumber })} /></label>;
  }
  return <form className="card config" onSubmit={event => {
    event.preventDefault();
    if (ready && !active && allowed && valid.success) run(valid.data);
  }}>
    <h2>Experiment configuration</h2>
    <label>Question preset<select value={preset} onChange={e => applyPreset(e.target.value)}>
      <option value="">Custom question</option>
      {Object.keys(presets).map(name => <option key={name} value={name}>ANXA2 — {name}</option>)}
    </select></label>
    <label>Protein<input required value={draft.protein} onChange={e => edit({ protein: e.target.value })} /></label>
    <label>Question<textarea required rows={3} value={draft.question} onChange={e => edit({ question: e.target.value })} /></label>
    <fieldset><legend>Retrieval mode</legend><div className="modes">
      {modes.map(name => <label className="mode" key={name}>
        <input type="radio" name="mode" checked={draft.mode === name} onChange={() => edit({ mode: name })} />
        <span><strong className="capitalize">{name}</strong><small>{descriptions[name]}</small></span>
      </label>)}
    </div></fieldset>
    {(draft.mode === "graph" || draft.mode === "hybrid") && <small>Structured retrieval uses UniProt annotations, without RDF or SPARQL.</small>}
    <label>Model<select value={draft.model ?? ""} onChange={e => edit({ model: e.target.value || null })}>
      <option value="">Server default{capabilities && ` (${capabilities.default_model})`}</option>
      {capabilities?.allowed_models.map(model => <option key={model}>{model}</option>)}
    </select></label>
    <label>Language<select value={draft.language} onChange={e => edit({ language: e.target.value as QueryRequest["language"] })}>
      {languages.map(lang => <option value={lang} key={lang}>{{ en: "English", fr: "French", auto: "Auto" }[lang]}</option>)}
    </select></label>
    {numberField("max_tokens", "Max tokens", 4096)}
    <details><summary>Advanced options</summary>
      {applies("limit") && numberField("limit", "Publication limit", 50)}
      {applies("top_k") && numberField("top_k", "Top passages (top_k)", 20)}
      {applies("abstracts_only") && <label><input type="checkbox" checked={draft.abstracts_only}
        onChange={e => edit({ abstracts_only: e.target.checked })} /> Abstracts only</label>}
      {!applies("limit") && <small>Documentary options do not apply to this mode.</small>}
    </details>
    {!valid.success && <small role="status">{valid.error.issues[0].path.join(".")}: {valid.error.issues[0].message}</small>}
    {active ? <button type="button" disabled={stopping} onClick={stop}>Stop experiment</button>
      : <button disabled={!ready || !allowed || !valid.success}>Run experiment</button>}
  </form>;
}
