import { z } from "zod";
import { queryRequest, queryResult, utc, type QueryRequest, type QueryResult, type StreamEvent } from "../contracts";
import { ReplayFailure, type ExperimentProvider } from "./types";

const requestShape = queryRequest.shape;
const recordedConfiguration = queryRequest.extend({
  mode: requestShape.mode.removeDefault(),
  language: requestShape.language.removeDefault(),
  model: requestShape.model.unwrap().unwrap(),
  max_tokens: requestShape.max_tokens.removeDefault(),
}).refine(config => {
  const documentary = config.mode === "document" || config.mode === "hybrid";
  return [config.limit, config.top_k, config.abstracts_only].every(value => (value !== undefined) === documentary);
});
const optionalProvenance = z.string().refine(value => value.trim().length > 0).nullable();
const replayEntry = z.strictObject({
  experiment_id: z.uuid(),
  timestamp: utc,
  configuration: recordedConfiguration,
  stream: z.boolean(),
  software_version: optionalProvenance,
  provenance: optionalProvenance,
  licensed_excerpts_omitted: z.boolean(),
});
const manifest = z.strictObject({
  format: z.literal("bionoesis.replay"),
  format_version: z.literal("1.0"),
  experiments: z.array(replayEntry).min(1),
}).refine(({ experiments }) => new Set(experiments.map(entry => entry.experiment_id.toLowerCase())).size === experiments.length);

export type ReplayEntry = z.infer<typeof replayEntry>;
export const replayDurationSeconds = 8;
const steps = 16;
const intervalMs = replayDurationSeconds * 1000 / steps;

async function loadJson(url: URL, signal: AbortSignal, what: string): Promise<unknown> {
  let response: Response;
  try {
    signal.throwIfAborted();
    response = await fetch(url.href, { signal, mode: "same-origin", credentials: "omit", redirect: "error" });
    signal.throwIfAborted();
  } catch {
    signal.throwIfAborted();
    throw new ReplayFailure(`${what} could not be loaded.`);
  }
  if (!response.ok) throw new ReplayFailure(`${what} could not be loaded.`);
  try {
    const bytes = await response.arrayBuffer();
    signal.throwIfAborted();
    const data: unknown = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
    signal.throwIfAborted();
    return data;
  } catch {
    signal.throwIfAborted();
    throw new ReplayFailure(`${what} contains invalid JSON or invalid UTF-8.`);
  }
}

function wait(signal: AbortSignal) {
  signal.throwIfAborted();
  return new Promise<void>((resolve, reject) => {
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", cancel);
      resolve();
    }, intervalMs);
    function cancel() {
      clearTimeout(timer);
      reject(signal.reason);
    }
    signal.addEventListener("abort", cancel, { once: true });
  });
}

function matchesEvidence(result: QueryResult) {
  const { structured, documentary } = result.retrieval;
  if (structured.length && result.mode !== "graph" && result.mode !== "hybrid") return false;
  if (documentary.length && result.mode !== "document" && result.mode !== "hybrid") return false;
  const sources = new Map(result.references.map(ref => [ref.id, ref.source]));
  return structured.every(item => sources.get(item.reference_id) === "UniProt")
    && documentary.every(item => sources.get(item.reference_id) === "Europe PMC");
}

function matchesResult(entry: ReplayEntry, result: QueryResult) {
  const { configuration: config } = entry;
  const { generation, documentary, structured } = result.configuration;
  return result.experiment_id === entry.experiment_id && result.timestamp === entry.timestamp
    && result.mode === config.mode && result.question === config.question && result.protein.input === config.protein
    && generation.language === config.language && generation.num_predict === config.max_tokens
    && generation.stream === entry.stream && result.models.generation.requested === config.model
    && (structured !== null) === (config.mode === "graph" || config.mode === "hybrid")
    && documentary?.limit === config.limit && documentary?.top_k === config.top_k
    && documentary?.abstracts_only === config.abstracts_only;
}

/** The deployment base is a same-origin directory; no manifest field is treated as a URL. */
export function createReplaySource(deploymentBase: URL) {
  if (!/^https?:$/.test(deploymentBase.protocol) || deploymentBase.origin !== location.origin
      || deploymentBase.username || deploymentBase.password || !deploymentBase.pathname.endsWith("/")
      || deploymentBase.search || deploymentBase.hash) {
    throw new Error("Replay requires a same-origin deployment directory.");
  }
  const root = new URL("replay/", deploymentBase);

  return {
    attributionsUrl: new URL("ATTRIBUTIONS.md", root).href,
    async loadCatalogue(signal: AbortSignal) {
      const data = await loadJson(new URL("manifest.json", root), signal, "Replay catalogue");
      signal.throwIfAborted();
      const parsed = manifest.safeParse(data);
      if (!parsed.success) throw new ReplayFailure("Replay catalogue is invalid or uses an unsupported format.");
      return parsed.data.experiments;
    },
    forExperiment(entry: ReplayEntry): ExperimentProvider {
      return {
        async *execute(request: QueryRequest, signal: AbortSignal): AsyncGenerator<StreamEvent> {
          signal.throwIfAborted();
          const parsed = replayEntry.safeParse(entry);
          if (!parsed.success || Object.keys(requestShape).some(key => {
            const field = key as keyof QueryRequest;
            return request[field] !== parsed.data.configuration[field];
          })) throw new ReplayFailure("Replay requires a recorded configuration.");

          const archived = parsed.data;
          const data = await loadJson(new URL(`${archived.experiment_id}.json`, root), signal, "Recorded experiment");
          signal.throwIfAborted();
          const result = queryResult.safeParse(data);
          if (!result.success || !matchesResult(archived, result.data) || !matchesEvidence(result.data)) {
            throw new ReplayFailure("Recorded experiment is invalid or does not match the catalogue.");
          }

          let sequence = 0;
          const envelope = () => ({ event_schema_version: "1.0" as const, experiment_id: archived.experiment_id,
            sequence: ++sequence, timestamp: new Date().toISOString() });
          // These events describe local playback only. No server-stage events are reconstructed.
          yield { ...envelope(), type: "started", data: { api_version: "1", result_schema_version: "1.0", mode: result.data.mode } };
          const points = Array.from(result.data.answer ?? "");
          let offset = 0;
          for (let step = 1; step <= steps; step++) {
            await wait(signal);
            signal.throwIfAborted();
            const end = Math.ceil(points.length * step / (steps - 1));
            if (step < steps && end > offset) {
              yield { ...envelope(), type: "chunk", data: { text: points.slice(offset, end).join("") } };
              offset = end;
            }
          }
          yield { ...envelope(), type: "completed", data: { api_version: "1", delivery: { provider: "replay" }, result: result.data } };
        },
      };
    },
  };
}

export type ReplaySource = ReturnType<typeof createReplaySource>;
