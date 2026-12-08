import { z } from "zod";
import { capabilities, errorResponse, health, type QueryRequest } from "../contracts";
import { readExperiment } from "./ndjson";
import type { ExperimentProvider } from "./types";

export class PublicFailure extends Error {
  constructor(status: number, data: z.infer<typeof errorResponse>, streamed: boolean) {
    const { error } = data;
    const fields = error.details.map(item => `${item.location.join(".")}: ${item.kind}`);
    super([`${streamed ? "Experiment error" : "HTTP rejection"} ${status} · ${error.code}: ${error.message}`,
      error.source, ...fields].filter(Boolean).join(" · "));
  }
}

async function discover<T>(path: string, schema: z.ZodType<T>, signal: AbortSignal) {
  const response = await fetch(`/api/v1/${path}`, { signal, cache: "no-store", redirect: "error" });
  if (!response.ok) throw new Error("API discovery unavailable.");
  return schema.parse(await response.json());
}

export const live = {
  health: (signal: AbortSignal) => discover("health", health, signal),
  capabilities: (signal: AbortSignal) => discover("capabilities", capabilities, signal),
  async *execute(request: QueryRequest, signal: AbortSignal) {
    const response = await fetch("/api/v1/query/stream", {
      method: "POST", headers: { "Content-Type": "application/json", Accept: "application/x-ndjson" },
      body: JSON.stringify(request), signal, redirect: "error",
    });
    const mime = response.headers.get("content-type")?.split(";")[0].trim();
    if (!response.ok) {
      if (mime === "application/json") {
        const parsed = errorResponse.safeParse(await response.json().catch(() => null));
        if (parsed.success) throw new PublicFailure(response.status, parsed.data, false);
      }
      throw new Error(`HTTP ${response.status}: no valid public error response.`);
    }
    if (response.status !== 200 || mime !== "application/x-ndjson" || !response.body) {
      throw new Error("Expected an HTTP 200 NDJSON stream.");
    }
    yield* readExperiment(response.body, request);
  },
} satisfies ExperimentProvider & {
  health(signal: AbortSignal): Promise<z.infer<typeof health>>;
  capabilities(signal: AbortSignal): Promise<z.infer<typeof capabilities>>;
};
