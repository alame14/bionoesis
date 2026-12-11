import { z } from "zod";
import { capabilities, errorResponse, health, type ErrorResponse, type QueryRequest } from "../contracts";
import { readExperiment } from "./ndjson";
import { DeliveryFailure, type ExperimentProvider } from "./types";

export class PublicFailure extends DeliveryFailure {
  constructor(status: number, readonly data: ErrorResponse) {
    super("http_rejected", `HTTP rejection ${status}`, status);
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
        if (parsed.success) throw new PublicFailure(response.status, parsed.data);
      }
      throw new DeliveryFailure("http_rejected", `HTTP rejection ${response.status}`, response.status);
    }
    if (response.status !== 200 || mime !== "application/x-ndjson" || !response.body) {
      throw new DeliveryFailure("invalid_stream", "Expected an HTTP 200 NDJSON stream.", response.status);
    }
    try {
      yield* readExperiment(response.body, request);
    } catch (error) {
      if (error instanceof DeliveryFailure) throw new DeliveryFailure(error.reason, error.message, 200);
      throw new DeliveryFailure("transport_interrupted", "Experiment connection was interrupted.", 200);
    }
  },
} satisfies ExperimentProvider & {
  health(signal: AbortSignal): Promise<z.infer<typeof health>>;
  capabilities(signal: AbortSignal): Promise<z.infer<typeof capabilities>>;
};
