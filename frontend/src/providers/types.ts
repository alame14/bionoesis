import type { QueryRequest, StreamEvent } from "../contracts";

export interface ExperimentProvider {
  execute(request: QueryRequest, signal: AbortSignal): AsyncIterable<StreamEvent>;
}

export class DeliveryFailure extends Error {
  constructor(
    readonly reason: "transport_interrupted" | "missing_terminal" | "invalid_stream" | "http_rejected",
    message: string,
    readonly httpStatus?: number,
  ) { super(message); }
}
