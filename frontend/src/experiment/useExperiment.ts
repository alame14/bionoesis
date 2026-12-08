import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import type { Capabilities, QueryRequest, QueryResult, StreamEvent } from "../contracts";
import { live, PublicFailure } from "../providers/live";

type Status = "Idle" | "Submitting" | "Running" | "Completed" | "No evidence" | "Failed" | "Cancellation requested" | "Cancelled locally";
export type Progress = Extract<StreamEvent, { type: "progress" }>;
interface State {
  status: Status; request?: QueryRequest; result?: QueryResult; failure?: string;
  text: string; progress: Progress[];
}
const initial: State = { status: "Idle", text: "", progress: [] };
type Action = { request: QueryRequest } | { event: StreamEvent } | { status: Status; failure?: string };
function reduce(state: State, action: Action): State {
  if ("request" in action) return { ...initial, status: "Submitting", request: action.request };
  if ("status" in action) return { ...state, ...action };
  const { event } = action;
  switch (event.type) {
    case "started": return { ...state, status: "Running" };
    case "progress": return { ...state, progress: [...state.progress, event] };
    case "chunk": return { ...state, text: state.text + event.data.text };
    case "completed": return { ...state, result: event.data.result,
      status: event.data.result.status === "completed" ? "Completed" : "No evidence" };
    case "error": return { ...state, status: "Failed", failure: new PublicFailure(event.data.http_status, event.data, true).message };
  }
}
type Availability = "Checking API" | "API available" | "API busy" | "API unavailable";

export function useExperiment(provider = live) {
  const [state, dispatch] = useReducer(reduce, initial);
  const [availability, availabilityChanged] = useState<Availability>("Checking API");
  const [caps, setCaps] = useState<Capabilities>();
  const [capsError, setCapsError] = useState(false);
  const [epoch, setEpoch] = useState(0);
  const execution = useRef<AbortController | null>(null);
  const admission = useRef(false);
  const generation = useRef(0);
  const refresh = useCallback(() => {
    generation.current++;
    admission.current = false;
    availabilityChanged("Checking API");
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
          availabilityChanged(info.busy ? "API busy" : "API available");
          admission.current = !info.busy;
        }
      } catch {
        if (active && owner === generation.current) {
          availabilityChanged("API unavailable");
          admission.current = false;
        }
      } finally { if (active && owner === generation.current) timer = setTimeout(check, 2000); }
    }
    void check();
    return () => { active = false; clearTimeout(timer); controller.abort(); };
  }, [provider, epoch]);
  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const data = await provider.capabilities(AbortSignal.any([controller.signal, AbortSignal.timeout(4000)]));
        if (active) { setCaps(data); setCapsError(!data.streaming.available); }
      } catch {
        if (active) { setCapsError(true); setCaps(undefined); timer = setTimeout(load, 5000); }
      }
    }
    void load();
    return () => { active = false; clearTimeout(timer); controller.abort(); };
  }, [provider, epoch]);
  useEffect(() => () => {
    const controller = execution.current;
    execution.current = null;
    controller?.abort();
  }, []);

  async function run(request: QueryRequest) {
    if (execution.current || !admission.current || !caps?.streaming.available) return;
    const controller = new AbortController();
    execution.current = controller;
    dispatch({ request });
    try {
      for await (const event of provider.execute(request, controller.signal)) {
        controller.signal.throwIfAborted();
        if (execution.current === controller) dispatch({ event });
      }
    } catch (error) {
      if (execution.current === controller) {
        if (controller.signal.aborted) dispatch({ status: "Cancelled locally" });
        else dispatch({ status: "Failed", failure: error instanceof Error ? error.message : "Experiment transport failed." });
      }
    } finally {
      if (execution.current === controller) {
        execution.current = null;
        controller.abort();
        refresh();
      }
    }
  }
  function stop() {
    if (!execution.current || execution.current.signal.aborted) return;
    dispatch({ status: "Cancellation requested" });
    execution.current.abort();
  }
  const active = ["Submitting", "Running", "Cancellation requested"].includes(state.status);
  return { state, availability, caps, capsError, run, stop, active,
    ready: availability === "API available" && Boolean(caps?.streaming.available) && !active };
}
