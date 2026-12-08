import { act, renderHook, waitFor } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { useExperiment } from "../src/experiment/useExperiment";
import { capabilities, type StreamEvent } from "../src/contracts";
import { initial } from "../src/components/ExperimentForm";

test.each([true, false])("Stop owns only the browser stream, before started=%s", async early => {
  let busy = false;
  const probe = vi.fn(async () => ({ status: "ok" as const, busy, version: "test" }));
  const caps = capabilities.parse({ api_version: "1", result_schema_version: "1.0", software_version: "test",
    modes: [], languages: [], default_model: "test", allowed_models: ["test"], model_availability: "not_checked",
    max_concurrent_experiments: 1, queue_enabled: false, streaming: { available: true, media_type: "application/x-ndjson", events: [] },
    request_schema: {}, parameter_applicability: {} });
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
  const { result, unmount } = renderHook(() => useExperiment(provider));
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
