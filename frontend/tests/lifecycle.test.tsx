import { act, renderHook, waitFor } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { useLiveExperiment } from "../src/experiment/useLiveExperiment";
import { capabilities, type StreamEvent } from "../src/contracts";
import { initial } from "../src/components/ExperimentForm";
import direct from "./fixtures/direct.json";

const caps = capabilities.parse({ api_version: "1", result_schema_version: "1.0", software_version: "test",
  modes: [], languages: [], default_model: "test", allowed_models: ["test"], model_availability: "not_checked",
  max_concurrent_experiments: 1, queue_enabled: false, streaming: { available: true, media_type: "application/x-ndjson", events: [] },
  request_schema: {}, parameter_applicability: {} });
test.each([true, false])("Stop owns only the browser stream, before started=%s", async early => {
  let busy = false;
  const probe = vi.fn(async () => ({ status: "ok" as const, busy, version: "test" }));
  const execute = vi.fn(async function* (_request, signal: AbortSignal): AsyncGenerator<StreamEvent> {
    if (!early) {
      yield { type: "started", data: { api_version: "1", result_schema_version: "1.0", mode: "hybrid" },
        event_schema_version: "1.0", experiment_id: "test", timestamp: "test", sequence: 1 };
    }
    await new Promise((_, reject) => {
      signal.throwIfAborted();
      signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    });
  });
  const provider = { health: probe, capabilities: async () => caps, execute };
  const { result, unmount } = renderHook(() => useLiveExperiment(provider));
  await waitFor(() => expect(result.current.ready).toBe(true));
  act(() => { void result.current.run(initial); void result.current.run(initial); });
  await waitFor(() => expect(result.current.state.status).toBe(early ? "Submitting" : "Running"));
  busy = true;
  act(() => result.current.stop());
  await waitFor(() => expect(result.current.state.status).toBe("Cancelled locally"));
  await waitFor(() => expect(result.current.availability).toBe("API busy"));
  act(() => { void result.current.run(initial); });
  expect(execute).toHaveBeenCalledTimes(1);
  busy = false;
  await waitFor(() => expect(result.current.ready).toBe(true), { timeout: 3500 });
  act(() => { void result.current.run(initial); });
  unmount();
  expect(execute.mock.calls.at(-1)?.[1].aborted).toBe(true);
});

test("health polling recovers from downtime without readmitting against stale capabilities", async () => {
  vi.useFakeTimers();
  try {
    const healthy = { status: "ok" as const, busy: false, version: "test" };
    const health = vi.fn().mockResolvedValueOnce(healthy).mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce({ ...healthy, busy: true }).mockResolvedValue(healthy);
    const capabilities = vi.fn().mockResolvedValueOnce(caps).mockResolvedValue({
      ...caps, streaming: { ...caps.streaming, available: false },
    });
    const execute = vi.fn(async function* () { yield* []; });
    const provider = { health, capabilities, execute };
    const { result, unmount } = renderHook(() => useLiveExperiment(provider));
    await act(async () => {});
    expect(result.current.ready).toBe(true);
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(result.current.availability).toBe("API unavailable");
    expect(result.current.caps).toBeUndefined();
    expect(capabilities).toHaveBeenCalledTimes(1);
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(result.current.availability).toBe("API busy");
    expect(capabilities).toHaveBeenCalledTimes(2);
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(result.current.availability).toBe("API available");
    expect(result.current.ready).toBe(false);
    await act(async () => result.current.run(initial));
    expect(execute).not.toHaveBeenCalled();
    unmount();
    await vi.advanceTimersByTimeAsync(5000);
    expect(health).toHaveBeenCalledTimes(4);
  } finally { vi.useRealTimers(); }
});

test("a Stop during iterator cleanup cannot replace a validated terminal", async () => {
  let release!: () => void;
  const cleanup = new Promise<void>(resolve => { release = resolve; });
  const execute = vi.fn(async function* (): AsyncGenerator<StreamEvent> {
    try {
      yield { type: "started", sequence: 1, timestamp: direct.timestamp, event_schema_version: "1.0",
        experiment_id: direct.experiment_id, data: { mode: "hybrid", api_version: "1", result_schema_version: "1.0" } };
      yield { type: "error", sequence: 2, timestamp: direct.timestamp, event_schema_version: "1.0",
        experiment_id: direct.experiment_id, data: {
          api_version: "1", experiment_id: direct.experiment_id, http_status: 504,
          error: { code: "dependency_timeout", message: "A required service timed out.", retryable: true, details: [] },
        } };
    } finally { await cleanup; }
  });
  const provider = { execute, capabilities: async () => caps,
    health: async () => ({ status: "ok" as const, busy: false, version: "test" }) };
  const { result } = renderHook(() => useLiveExperiment(provider));
  await waitFor(() => expect(result.current.ready).toBe(true));
  act(() => { void result.current.run(initial); });
  await waitFor(() => expect(result.current.state.status).toBe("Failed"));
  act(() => result.current.stop());
  expect(result.current.state.end?.reason).toBe("server_error");
  await act(async () => release());
  expect(result.current.state.status).toBe("Failed");
});
