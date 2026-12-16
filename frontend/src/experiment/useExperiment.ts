import { useEffect, useReducer, useRef } from "react";
import type { QueryRequest, QueryResult, StreamEvent } from "../contracts";
import { DeliveryFailure, PublicFailure, ReplayFailure, type ExperimentProvider } from "../providers/types";
import type { Progress } from "./phases";

type Status = "Idle" | "Submitting" | "Running" | "Completed" | "No evidence" | "Failed" | "Cancellation requested"
  | "Cancelled locally" | "Interrupted" | "Request rejected";
type Started = Extract<StreamEvent, { type: "started" }>;
type ServerError = Extract<StreamEvent, { type: "error" }>;
type End =
  | { reason: "server_error"; event: ServerError }
  | { reason: "http_rejected"; httpStatus?: number; rejection?: PublicFailure["data"] }
  | { reason: "replay_error"; message: string }
  | { reason: "cancelled_locally" | "transport_interrupted" | "missing_terminal" | "invalid_stream"; httpStatus?: number };
type Timing = { ended_at: string; elapsed_seconds: number };
export interface State {
  status: Status; request?: QueryRequest; result?: QueryResult; started?: Started;
  submittedAt?: string; end?: End & Timing;
  text: string; progress: Progress[];
  chunks: { sequence: number; timestamp: string; text: string }[];
}
const initial: State = { status: "Idle", text: "", progress: [], chunks: [] };
type Action = { request: QueryRequest; submittedAt: string }
  | { event: Exclude<StreamEvent, ServerError> } | { end: End & Timing } | { status: Status };
function reduce(state: State, action: Action): State {
  if ("request" in action) return { ...initial, ...action, status: "Submitting" };
  if ("end" in action) {
    const { reason } = action.end;
    const status = reason === "server_error" || reason === "replay_error" ? "Failed" : reason === "http_rejected" ? "Request rejected"
      : reason === "cancelled_locally" ? "Cancelled locally" : "Interrupted";
    return { ...state, status, end: action.end };
  }
  if ("status" in action) return { ...state, ...action };
  const { event } = action;
  switch (event.type) {
    case "started": return { ...state, status: "Running", started: event };
    case "progress": return { ...state, progress: [...state.progress, event] };
    case "chunk": return { ...state, text: state.text + event.data.text,
      chunks: [...state.chunks, { sequence: event.sequence, timestamp: event.timestamp, text: event.data.text }] };
    case "completed": return { ...state, result: event.data.result,
      status: event.data.result.status === "completed" ? "Completed" : "No evidence" };
  }
}
type LiveAdmission = { canRun: () => boolean; settled: () => void };
type Execution = { controller: AbortController; ended: boolean; finish: (end: End) => void };

export function useExperiment(provider?: ExperimentProvider, live?: LiveAdmission) {
  const [state, dispatch] = useReducer(reduce, initial);
  const execution = useRef<Execution | null>(null);
  useEffect(() => () => {
    const owner = execution.current;
    execution.current = null;
    owner?.controller.abort();
  }, []);

  async function run(request: QueryRequest) {
    if (!provider || execution.current || (live && !live.canRun())) return;
    const controller = new AbortController();
    const startedAt = performance.now();
    const owner: Execution = {
      controller, ended: false,
      finish(end) {
        owner.ended = true;
        dispatch({ end: { ...end, ended_at: new Date().toISOString(),
          elapsed_seconds: (performance.now() - startedAt) / 1000 } });
      },
    };
    execution.current = owner;
    dispatch({ request, submittedAt: new Date().toISOString() });
    try {
      for await (const event of provider.execute(request, controller.signal)) {
        if (execution.current !== owner) return;
        // Live confirms its terminal through EOF; Replay confirms the archive before playback.
        if (event.type === "error") { owner.finish({ reason: "server_error", event }); return; }
        if (event.type === "completed") { owner.ended = true; dispatch({ event }); return; }
        controller.signal.throwIfAborted();
        dispatch({ event });
      }
      controller.signal.throwIfAborted();
      owner.finish({ reason: "missing_terminal" });
    } catch (error) {
      if (execution.current === owner && !owner.ended) {
        const httpStatus = error instanceof DeliveryFailure ? error.httpStatus : undefined;
        if (controller.signal.aborted) owner.finish({ reason: "cancelled_locally", httpStatus });
        else if (error instanceof PublicFailure) owner.finish({ reason: "http_rejected", httpStatus, rejection: error.data });
        else if (error instanceof ReplayFailure) owner.finish({ reason: "replay_error", message: error.message });
        else owner.finish({ reason: error instanceof DeliveryFailure ? error.reason : "transport_interrupted", httpStatus });
      }
    } finally {
      if (execution.current === owner) {
        execution.current = null;
        controller.abort();
        live?.settled();
      }
    }
  }
  function stop() {
    const owner = execution.current;
    if (!owner || owner.ended || owner.controller.signal.aborted) return;
    if (live) dispatch({ status: "Cancellation requested" });
    else {
      // Detach a local playback even if its pending read settles after a new run.
      execution.current = null;
      owner.finish({ reason: "cancelled_locally" });
    }
    owner.controller.abort();
  }
  const active = ["Submitting", "Running", "Cancellation requested"].includes(state.status);
  return { state, run, stop, active };
}
