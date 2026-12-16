import type { Capabilities, ErrorResponse, health, QueryRequest, StreamEvent } from "../contracts";
import type { z } from "zod";

export interface ExperimentProvider {
  execute(request: QueryRequest, signal: AbortSignal): AsyncIterable<StreamEvent>;
}

export interface LiveProvider extends ExperimentProvider {
  health(signal: AbortSignal): Promise<z.infer<typeof health>>;
  capabilities(signal: AbortSignal): Promise<Capabilities>;
}

export class DeliveryFailure extends Error {
  constructor(
    readonly reason: "transport_interrupted" | "missing_terminal" | "invalid_stream" | "http_rejected",
    message: string,
    readonly httpStatus?: number,
  ) { super(message); }
}

export class PublicFailure extends DeliveryFailure {
  constructor(status: number, readonly data: ErrorResponse) {
    super("http_rejected", `HTTP rejection ${status}`, status);
  }
}

export class ReplayFailure extends Error {}
