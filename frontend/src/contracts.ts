import { z } from "zod";

export const mode = z.enum(["direct", "document", "graph", "hybrid"]);
export type Mode = z.infer<typeof mode>;
const language = z.enum(["auto", "fr", "en"]);
const source = z.enum(["UniProt", "Europe PMC", "Ollama"]);
const text = z.string();
const flag = z.boolean();
const count = z.int().nonnegative();
const seconds = z.number().nonnegative();
const dict = <T extends z.ZodType>(value: T) => z.record(text, value);
const usable = (max: number) => text.refine(
  value => value.isWellFormed() && value.trim().length > 0 && [...value].length <= max,
  `Enter nonblank Unicode text of at most ${max} characters.`,
);
export const queryRequest = z.strictObject({
  question: usable(4000), protein: usable(128), mode: mode.default("direct"),
  language: language.default("auto"), model: usable(128).nullable().optional(),
  max_tokens: z.int().min(1).max(4096).default(1024),
  limit: z.int().min(1).max(50).optional(), top_k: z.int().min(1).max(20).optional(),
  abstracts_only: flag.optional(),
});
export type QueryRequest = z.infer<typeof queryRequest>;

export const health = z.object({ status: z.literal("ok"), version: text, busy: flag });
export const capabilities = z.object({
  api_version: z.literal("1"), result_schema_version: z.literal("1.0"), software_version: text,
  modes: z.array(z.object({ mode, sources: z.array(source) })), languages: z.array(language),
  default_model: text, allowed_models: z.array(text), model_availability: z.literal("not_checked"),
  max_concurrent_experiments: z.literal(1), queue_enabled: z.literal(false),
  streaming: z.object({ available: flag, media_type: z.literal("application/x-ndjson"), events: z.array(text) }),
  request_schema: dict(z.json()), parameter_applicability: dict(z.array(mode)),
});
export type Capabilities = z.infer<typeof capabilities>;

const identifiers = z.object({ doi: text.nullish(), pmid: text.nullish(), pmcid: text.nullish() });
const provenance = z.object({
  operation_id: text, source, data_origin: z.enum(["network", "cache_fresh", "cache_stale"]).nullable(),
  fetched_at: text.nullable(), age_seconds: seconds.nullable(), stale: flag, content_sha256: text.nullable(),
});
const referenceBase = { id: text, url: text, provenance: z.array(provenance) };
const reference = z.discriminatedUnion("source", [
  z.object({ ...referenceBase, source: z.literal("UniProt"), field: text }),
  z.object({
    ...referenceBase, source: z.literal("Europe PMC"), identifier: text, title: text.nullable(),
    authors: text.nullable(), year: text.nullable(), content_type: text, doi: text.nullable(), identifiers,
    source_records: z.array(z.object({ source: text, identifier: text, url: text, identifiers })),
    content_selection: z.object({ requested: text, selected: text, reason: text }),
  }),
]);
const group = z.object({ record_indices: z.array(count), identifiers: dict(z.array(text)) });
const retrieval = z.object({
  structured: z.array(z.object({ reference_id: text, category: text, value: text, field: text, evidence: z.array(dict(z.json())) })),
  documentary: z.array(z.object({ reference_id: text, text, score: z.number() })),
  operations: z.array(z.object({
    operation_id: text, source, operation: text, outcome: text.nullable(), data_origin: text.nullable(),
    fetched_at: text.nullable(), age_seconds: seconds.nullable(), stale: flag, content_sha256: text.nullable(),
    duration_seconds: seconds.nullable(), retry_wait_duration_seconds: seconds.nullable(), unavailable_reason: text.nullable(),
  })),
  deduplication: z.object({ records_received: count, publications_retained: count, duplicates_removed: count,
    groups: z.array(group), conflicts: z.array(group) }).nullable(),
  statistics: z.object({ documentary: dict(count.nullable()).nullable(),
    structured: z.object({ annotations_retrieved: count, annotations_by_category: dict(count) }).nullable() }).nullable(),
  omissions: z.object({ structured: count.nullable(), documentary: count.nullable() }),
});
const configuration = z.object({
  generation: z.object({ language, timeout_seconds: seconds, stream: flag, think: z.literal(false), num_predict: count }),
  documentary: z.object({ timeout_seconds: seconds, limit: count, top_k: count, abstracts_only: flag, chunk_size_characters: count }).nullable(),
  structured: z.object({ timeout_seconds: seconds }).nullable(),
  cache: z.object({ enabled: flag, refresh: flag, ttl_seconds: seconds, allow_stale: flag, format_version: count }),
  source_requests: z.object({ policy: text, sources: dict(z.object({ max_attempts: count, delays_seconds: z.array(seconds),
    retry_statuses: z.array(count), retry_after_cap_seconds: seconds })) }).nullable(),
  prompt_budget_characters: count.nullish(), budget_includes_language_instruction: flag.nullish(),
});
const models = z.object({
  generation: z.object({ requested: text, reported: text.nullable() }),
  embeddings: z.object({ name: text, used: flag, loaded: flag.nullable(), revision: text.nullable(),
    encoding: z.object({ version: count, backend: text, max_seq_length: count, normalize_embeddings: flag,
      convert_to_numpy: flag, dtype: text, prefixes: z.array(text), sentence_transformers: text,
      transformers: text, torch: text, tokenizers: text }).nullable(),
    provenance: z.object({ method: text, resolved: flag, loaded_verification: text,
      vectors_reused_without_loading: flag, integrity: text }).nullable() }).nullable(),
});
const metrics = z.object({
  pipeline_duration_seconds: seconds, preflight_duration_seconds: seconds.nullable(), time_to_first_response_seconds: seconds.nullable(),
  generation: z.object({ total_duration_seconds: seconds.nullable(), load_duration_seconds: seconds.nullable(),
    prompt_eval_duration_seconds: seconds.nullable(), prompt_eval_count: count.nullable(), eval_duration_seconds: seconds.nullable(),
    eval_count: count.nullable(), tokens_per_second: seconds.nullable(), done_reason: text.nullable(),
    time_to_first_token_seconds: seconds.nullable() }).nullable(),
  stage_durations_seconds: dict(seconds.nullable()),
  cache: z.object({ counters: dict(dict(count)), durations_seconds: dict(seconds.nullable()), stale_entries_used: count,
    avoided: dict(count), estimated_saved_duration_seconds: z.null() }),
  retry_wait_duration_seconds: seconds.nullable(),
  memory: z.object({ scope: z.literal("current_python_process_rss_snapshots"), python_rss_max_observed_bytes: count.nullable() }),
  context_characters: count.nullable(), prompt_characters: count.nullable(), hybrid_prompt_characters: count.nullable(),
});
export const utc = z.iso.datetime({ offset: true }).refine(value => /(?:Z|[+-]00:00)$/.test(value));
export const queryResult = z.object({
  schema_version: z.literal("1.0"), experiment_id: text, timestamp: utc, status: z.enum(["completed", "no_evidence"]),
  question: text, mode, protein: z.object({ input: text, resolved: z.object({
    accession: text, name: text, gene: text, organism: text, reviewed: flag, url: text,
  }).nullable() }), configuration, models, retrieval, references: z.array(reference),
  context: text.nullable(), prompt: text.nullable(), answer: text.nullable(), metrics,
  degradation: z.object({ active: flag, events: z.array(z.object({ kind: text, source: source.nullable(),
    operation_id: text.nullable(), reason: text.nullable(), fetched_at: text.nullable(), age_seconds: seconds.nullable() })) }),
  warnings: z.array(z.object({ code: text, source: source.nullish() })),
}).refine(result => {
  const ids = new Set(result.references.map(ref => ref.id));
  const evidence = [...result.retrieval.documentary, ...result.retrieval.structured];
  if (ids.size !== result.references.length || evidence.some(item => !ids.has(item.reference_id))) return false;
  if (result.degradation.active !== Boolean(result.degradation.events.length)) return false;
  if (result.status === "completed") return result.answer !== null && result.prompt !== null && result.metrics.generation !== null;
  return result.mode !== "direct" && !evidence.length && result.answer === null && result.prompt === null
    && result.context === null && result.metrics.generation === null;
}, "Inconsistent public result");
export type QueryResult = z.infer<typeof queryResult>;
export const response = z.object({ api_version: z.literal("1"),
  delivery: z.object({ provider: z.enum(["live", "replay"]) }), result: queryResult });
export const errorResponse = z.object({
  api_version: z.literal("1"), experiment_id: text.nullable(), error: z.object({
    code: text, message: text, source: source.nullish(), retryable: flag.default(false),
    details: z.array(z.object({ location: z.array(z.union([text, z.int()])), kind: text })).default([]),
  }),
});
export type ErrorResponse = z.infer<typeof errorResponse>;
const envelope = { event_schema_version: z.literal("1.0"), experiment_id: z.uuid(), sequence: z.int().positive(), timestamp: utc };
export const streamEvent = z.discriminatedUnion("type", [
  z.object({ ...envelope, type: z.literal("started"), data: z.object({ mode, api_version: z.literal("1"), result_schema_version: z.literal("1.0") }) }),
  z.object({ ...envelope, type: z.literal("progress"), data: z.object({ stage: text, state: z.enum(["started", "finished"]),
    duration_seconds: seconds.nullish(), outcome: z.enum(["returned", "error_or_interruption"]).nullish() }) }),
  z.object({ ...envelope, type: z.literal("chunk"), data: z.object({ text: text.min(1) }) }),
  z.object({ ...envelope, type: z.literal("completed"), data: response }),
  z.object({ ...envelope, type: z.literal("error"), data: errorResponse.extend({ http_status: z.int().min(400).max(599) }) }),
]);
export type StreamEvent = z.infer<typeof streamEvent>;
