import { z } from "zod";
import { queryRequest, utc, type ErrorResponse } from "../contracts";
import { knownStage, phaseStates, summarizePhases } from "./phases";
import type { State } from "./useExperiment";

const publicMessages = {
  invalid_protein: "Provide an unambiguous human protein identifier.",
  context_budget_exceeded: "The question exceeds the fixed context budget.",
  embedding_unavailable: "A supported local embedding model is required.",
  model_unavailable: "The selected generation model is not installed.",
  output_blocked: "The output consumer is not accepting events.",
  execution_cancelled: "Experiment execution was cancelled.",
  invalid_generation: "The generation service returned an invalid response.",
  dependency_timeout: "A required service timed out.",
  dependency_unavailable: "A required service request failed.",
  invalid_source_response: "A required service returned invalid data.",
  logging_failure: "Application logging failed.",
  internal_error: "The experiment could not be completed.",
  invalid_request: "Request parameters are invalid.",
  http_error: "The requested HTTP operation is not available.",
  model_not_allowed: "The selected model is not allowed by this server.",
  experiment_in_progress: "Another experiment is still running.",
  server_closing: "The server is shutting down.",
} as const;
const publicCode = z.custom<keyof typeof publicMessages>(
  value => typeof value === "string" && Object.hasOwn(publicMessages, value),
);
const detailKind = z.enum(["missing", "extra_forbidden", "json_invalid", "model_attributes_type", "model_type",
  "string_type", "string_too_long", "string_too_short", "int_type", "bool_type", "literal_error", "enum",
  "greater_than_equal", "less_than_equal", "value_error"]);
const detailPart = z.union([z.enum(["body", "<unknown>", ...Object.keys(queryRequest.shape)]), z.int().nonnegative()]);
const publicError = z.strictObject({
  code: publicCode.nullable(), message: z.string().nullable(),
  source: z.enum(["UniProt", "Europe PMC", "Ollama"]).nullish(), retryable: z.boolean(),
  details: z.array(z.strictObject({ kind: detailKind, location: z.array(detailPart) })),
}).refine(value => value.message === null || (value.code !== null && value.message === publicMessages[value.code]));

export function projectPublicError({ error }: ErrorResponse) {
  const parsedCode = publicCode.safeParse(error.code);
  const code = parsedCode.success ? parsedCode.data : null;
  return {
    code, message: code && error.message === publicMessages[code] ? error.message : null,
    source: error.source, retryable: error.retryable,
    details: error.details.flatMap(item => {
      const kind = detailKind.safeParse(item.kind);
      return kind.success ? [{ kind: kind.data, location: item.location.map(part => {
        const parsed = detailPart.safeParse(part);
        return parsed.success ? parsed.data : "<unknown>";
      }) }] : [];
    }),
  };
}

const reason = z.enum(["server_error", "cancelled_locally", "transport_interrupted", "missing_terminal",
  "invalid_stream", "http_rejected"]);
const httpStatus = z.int().min(100).max(599);
const seconds = z.number().nonnegative();
const eventBase = { sequence: z.int().positive(), timestamp: utc };
const diagnosticEvent = z.discriminatedUnion("type", [
  z.strictObject({ ...eventBase, type: z.literal("started"), mode: queryRequest.shape.mode.removeDefault(),
    api_version: z.literal("1"), event_schema_version: z.literal("1.0"), result_schema_version: z.literal("1.0") }),
  z.strictObject({ ...eventBase, type: z.literal("progress"),
    stage: z.string().refine(knownStage).nullable(), state: z.enum(["started", "finished"]),
    outcome: z.enum(["returned", "error_or_interruption"]).nullish(), duration_seconds: seconds.nullish() }),
  z.strictObject({ ...eventBase, type: z.literal("chunk"), text: z.string().min(1) }),
  z.strictObject({ ...eventBase, type: z.literal("error") }),
]);
const diagnostic = z.strictObject({
  format: z.literal("bionoesis.web-diagnostic"), format_version: z.literal("1.0"),
  submitted_request: queryRequest,
  client: z.strictObject({
    outcome: z.enum(["failed", "cancelled", "interrupted", "rejected"]),
    origin: z.enum(["server", "client"]), reason, submitted_at: utc, ended_at: utc, elapsed_seconds: seconds,
  }),
  server: z.strictObject({
    experiment_id: z.uuid().nullable(), http_status: httpStatus.nullable(),
    terminal: z.literal("error").nullable(), terminal_http_status: httpStatus.min(400).nullable(),
    public_error: publicError.nullable(),
  }),
  events: z.array(diagnosticEvent),
  phases: z.array(z.enum(phaseStates)).length(5),
  partial_answer: z.strictObject({ partial: z.literal(true), text: z.string().min(1) }).nullable(),
}).refine(({ submitted_request, client, server, events, phases, partial_answer }) => {
  const started = events[0];
  const streamedError = client.reason === "server_error";
  const rejected = client.reason === "http_rejected";
  const outcome = streamedError ? "failed" : rejected ? "rejected"
    : client.reason === "cancelled_locally" ? "cancelled" : "interrupted";
  if (outcome !== client.outcome || client.origin !== (streamedError || rejected ? "server" : "client")
      || streamedError !== (server.terminal === "error")
      || streamedError !== (server.terminal_http_status !== null)
      || streamedError !== (events.at(-1)?.type === "error")
      || (streamedError && server.public_error === null)
      || (!streamedError && !rejected && server.public_error !== null)) return false;
  if (started && (started.type !== "started" || started.mode !== submitted_request.mode
      || server.experiment_id === null || server.http_status !== 200 || rejected)) return false;
  if (!started && server.experiment_id !== null && !rejected) return false;
  if (rejected && (server.http_status === null || Math.floor(server.http_status / 100) === 2 || events.length > 0)) return false;
  if (events.some((event, index) => event.sequence !== index + 1
      || (event.type === "started" && index !== 0) || (event.type === "error" && index !== events.length - 1))) return false;
  const receivedText = events.flatMap(event => event.type === "chunk" ? [event.text] : []).join("");
  if ((partial_answer?.text ?? "") !== receivedText) return false;
  const progress = events.flatMap(event => event.type === "progress" && event.stage !== null ? [{
    data: { ...event, stage: event.stage },
  }] : []);
  return summarizePhases(progress, submitted_request.mode, true).every((phase, index) => phase === phases[index]);
});

export function buildDiagnostic(state: State) {
  const { request, started, end, submittedAt, progress, chunks, text } = state;
  if (!request || !end || end.reason === "replay_error" || !submittedAt || state.result) return undefined;
  const serverError = end.reason === "server_error" ? end.event : undefined;
  const error = serverError?.data ?? (end.reason === "http_rejected" ? end.rejection : undefined);
  const rejectionId = z.uuid().safeParse(error?.experiment_id);
  const events: z.input<typeof diagnosticEvent>[] = [
    ...(started ? [{ type: "started" as const, sequence: started.sequence, timestamp: started.timestamp,
      event_schema_version: started.event_schema_version, ...started.data }] : []),
    ...progress.map(({ sequence, timestamp, data }) => ({ type: "progress" as const, sequence, timestamp,
      state: data.state, outcome: data.outcome, duration_seconds: data.duration_seconds,
      stage: knownStage(data.stage) ? data.stage : null })),
    ...chunks.map(chunk => ({ type: "chunk" as const, ...chunk })),
    ...(serverError ? [{ type: "error" as const, sequence: serverError.sequence, timestamp: serverError.timestamp }] : []),
  ];
  events.sort((left, right) => left.sequence - right.sequence);
  return diagnostic.parse({
    format: "bionoesis.web-diagnostic", format_version: "1.0",
    submitted_request: request,
    client: {
      outcome: serverError ? "failed" : end.reason === "http_rejected" ? "rejected"
        : end.reason === "cancelled_locally" ? "cancelled" : "interrupted",
      origin: serverError || end.reason === "http_rejected" ? "server" : "client",
      reason: end.reason, submitted_at: submittedAt, ended_at: end.ended_at, elapsed_seconds: end.elapsed_seconds,
    },
    server: {
      experiment_id: started?.experiment_id ?? (rejectionId.success ? rejectionId.data : null),
      http_status: started || end.reason === "server_error" ? 200 : end.httpStatus ?? null,
      terminal: serverError ? "error" : null, terminal_http_status: serverError?.data.http_status ?? null,
      public_error: error ? projectPublicError(error) : null,
    },
    events, phases: summarizePhases(progress, request.mode, true),
    partial_answer: text.length ? { partial: true, text } : null,
  });
}

export type Diagnostic = z.output<typeof diagnostic>;

const interruptions = {
  cancelled_locally: undefined, transport_interrupted: "Experiment connection was interrupted.",
  missing_terminal: "Experiment stream ended without a terminal event.",
  invalid_stream: "Experiment stream was invalid or truncated.",
};
export function describeEnd(end?: State["end"]) {
  if (!end || end.reason === "replay_error") return undefined;
  if (end.reason !== "server_error" && end.reason !== "http_rejected") return interruptions[end.reason];
  const data = end.reason === "server_error" ? end.event.data : end.rejection;
  const status = end.reason === "server_error" ? end.event.data.http_status : end.httpStatus;
  const error = data ? projectPublicError(data) : undefined;
  return [end.reason === "server_error" ? `Experiment error ${status}` : `HTTP rejection ${status}`,
    error?.code, error?.message, error?.source,
    ...(error?.details.map(item => `${item.location.join(".")}: ${item.kind}`) ?? [])].filter(Boolean).join(" · ");
}
