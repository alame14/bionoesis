import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import type { Capabilities, QueryRequest, QueryResult, StreamEvent } from "../contracts";
import { live, PublicFailure } from "../providers/live";
import { DeliveryFailure } from "../providers/types";
import type { Progress } from "./phases";

type Status = "Idle" | "Submitting" | "Running" | "Completed" | "No evidence" | "Failed" | "Cancellation requested"
  | "Cancelled locally" | "Interrupted" | "Request rejected";
type Started = Extract<StreamEvent, { type: "started" }>;
type ServerError = Extract<StreamEvent, { type: "error" }>;
type End =
  | { reason: "server_error"; event: ServerError }
  | { reason: "http_rejected"; httpStatus?: number; rejection?: PublicFailure["data"] }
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
    const status = reason === "server_error" ? "Failed" : reason === "http_rejected" ? "Request rejected"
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
type Availability = "Checking API" | "API available" | "API busy" | "API unavailable";

export function useExperiment(provider = live) {
  const [state, dispatch] = useReducer(reduce, initial);
  const [availability, availabilityChanged] = useState<Availability>("Checking API");
  const [caps, setCaps] = useState<Capabilities>();
  const [capsError, setCapsError] = useState(false);
  const [epoch, setEpoch] = useState(0);
  const execution = useRef<{ controller: AbortController; ended: boolean } | null>(null);
  const admission = useRef(false);
  const healthLost = useRef(false);
  const generation = useRef(0);
  const refresh = useCallback(() => {
    generation.current++;
    admission.current = false;
    setCaps(undefined);
    if (!healthLost.current) availabilityChanged("Checking API");
    setEpoch(value => value + 1);
  }, []);

  useEffect(() => {
    let active = true;
    const owner = generation.current;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function check() {
      try {
        const info = await provider.health(AbortSignal.any([controller.signal, AbortSignal.timeout(4000)]));
        if (active && owner === generation.current) {
          healthLost.current = false;
          availabilityChanged(info.busy ? "API busy" : "API available");
          admission.current = !info.busy;
        }
      } catch {
        if (active && owner === generation.current) {
          healthLost.current = true;
          setCaps(undefined);
          availabilityChanged("API unavailable");
          admission.current = false;
        }
      } finally { if (active && owner === generation.current) timer = setTimeout(check, 2000); }
    }
    void check();
    return () => { active = false; clearTimeout(timer); controller.abort(); };
  }, [provider, epoch]);
  const unavailable = availability === "API unavailable";
  useEffect(() => {
    if (unavailable) return;
    let active = true;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const data = await provider.capabilities(AbortSignal.any([controller.signal, AbortSignal.timeout(4000)]));
        if (active && !healthLost.current) { setCaps(data); setCapsError(!data.streaming.available); }
      } catch {
        if (active) { setCapsError(true); setCaps(undefined); timer = setTimeout(load, 5000); }
      }
    }
    void load();
    return () => { active = false; clearTimeout(timer); controller.abort(); };
  }, [provider, epoch, unavailable]);
  useEffect(() => () => {
    const owner = execution.current;
    execution.current = null;
    owner?.controller.abort();
  }, []);

  async function run(request: QueryRequest) {
    if (execution.current || !admission.current || !caps?.streaming.available) return;
    const controller = new AbortController();
    const owner = { controller, ended: false };
    execution.current = owner;
    const startedAt = performance.now();
    const finish = (end: End) => {
      owner.ended = true;
      dispatch({ end: { ...end, ended_at: new Date().toISOString(),
        elapsed_seconds: (performance.now() - startedAt) / 1000 } });
    };
    dispatch({ request, submittedAt: new Date().toISOString() });
    try {
      for await (const event of provider.execute(request, controller.signal)) {
        if (execution.current !== owner) return;
        // A terminal delivered by the provider has already been validated through EOF.
        if (event.type === "error") { finish({ reason: "server_error", event }); return; }
        if (event.type === "completed") { owner.ended = true; dispatch({ event }); return; }
        controller.signal.throwIfAborted();
        dispatch({ event });
      }
      controller.signal.throwIfAborted();
      finish({ reason: "missing_terminal" });
    } catch (error) {
      if (execution.current === owner && !owner.ended) {
        const httpStatus = error instanceof DeliveryFailure ? error.httpStatus : undefined;
        if (controller.signal.aborted) finish({ reason: "cancelled_locally", httpStatus });
        else if (error instanceof PublicFailure) finish({ reason: "http_rejected", httpStatus, rejection: error.data });
        else finish({ reason: error instanceof DeliveryFailure ? error.reason : "transport_interrupted", httpStatus });
      }
    } finally {
      if (execution.current === owner) {
        execution.current = null;
        controller.abort();
        refresh();
      }
    }
  }
  function stop() {
    const owner = execution.current;
    if (!owner || owner.ended || owner.controller.signal.aborted) return;
    dispatch({ status: "Cancellation requested" });
    owner.controller.abort();
  }
  const active = ["Submitting", "Running", "Cancellation requested"].includes(state.status);
  return { state, availability, caps, capsError, run, stop, active,
    ready: availability === "API available" && Boolean(caps?.streaming.available) && !active };
}
