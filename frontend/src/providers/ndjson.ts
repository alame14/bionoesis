import { streamEvent, type QueryRequest, type StreamEvent } from "../contracts";
import { DeliveryFailure } from "./types";

function invalid(message: string) { return new DeliveryFailure("invalid_stream", message); }

export async function* readExperiment(body: ReadableStream<Uint8Array>, request: QueryRequest): AsyncGenerator<StreamEvent> {
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
  let pending: Uint8Array[] = [];
  let pendingLength = 0;
  let id: string | undefined, sequence = 0, answer = "";
  let terminal: StreamEvent | undefined;
  let eof = false;
  try {
    while (!eof) {
      const { value, done } = await reader.read();
      eof = done;
      if (done) break;
      let start = 0;
      let end: number;
      while ((end = value.indexOf(0x0a, start)) >= 0) {
        let record = value.subarray(start, end);
        start = end + 1;
        if (pendingLength) {
          const joined = new Uint8Array(pendingLength + record.length);
          let offset = 0;
          for (const part of pending) {
            joined.set(part, offset);
            offset += part.length;
          }
          joined.set(record, offset);
          record = joined;
          pending = [];
          pendingLength = 0;
        }
        let line: string;
        try { line = decoder.decode(record); }
        catch { throw invalid("Invalid UTF-8 in experiment stream."); }
        // A BOM is tolerated only at the start of the stream, as before.
        if (sequence === 0) line = line.replace(/^\uFEFF/, "");
        let event: StreamEvent;
        try {
          event = streamEvent.parse(JSON.parse(line));
        } catch {
          throw invalid("Invalid NDJSON record or incompatible event schema.");
        }
        if (terminal || event.sequence !== ++sequence || (sequence === 1) !== (event.type === "started")
            || (id && event.experiment_id !== id)) throw invalid("Inconsistent experiment event order or identity.");
        id = event.experiment_id;
        if (event.type === "started" && event.data.mode !== request.mode) throw invalid("Unexpected execution mode.");
        if (event.type === "chunk") answer += event.data.text;
        if (event.type === "completed") {
          const result = event.data.result;
          if (event.data.delivery.provider !== "live" || result.experiment_id !== id || result.mode !== request.mode
              || result.question !== request.question || result.protein.input !== request.protein
              || !result.configuration.generation.stream || (result.answer ?? "") !== answer) {
            throw invalid("Final public result does not match the delivered experiment.");
          }
          terminal = event;
        } else if (event.type === "error") {
          if (event.data.experiment_id !== id) throw invalid("Unexpected terminal error identity.");
          terminal = event;
        } else yield event;
      }
      if (start < value.length) {
        pending.push(value.subarray(start));
        pendingLength += value.length - start;
      }
    }
    if (pendingLength) throw invalid("Truncated NDJSON record.");
    if (!terminal) throw new DeliveryFailure("missing_terminal", "Experiment stream ended without a terminal event.");
    yield terminal;
  } finally {
    try { if (!eof) await reader.cancel().catch(() => undefined); }
    finally { reader.releaseLock(); }
  }
}
