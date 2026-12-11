import { streamEvent, type QueryRequest, type StreamEvent } from "../contracts";
import { DeliveryFailure } from "./types";

function invalid(message: string) { return new DeliveryFailure("invalid_stream", message); }

export async function* readExperiment(body: ReadableStream<Uint8Array>, request: QueryRequest): AsyncGenerator<StreamEvent> {
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
  function decode(bytes?: Uint8Array, stream = false) {
    try { return decoder.decode(bytes, { stream }); }
    catch { throw invalid("Invalid UTF-8 in experiment stream."); }
  }
  let pending = "", id: string | undefined, sequence = 0, answer = "";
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
        // Finish each record before decoding bytes that belong to later records.
        let line = pending + decode(value.subarray(start, end));
        pending = "";
        start = end + 1;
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
        // Validate available bytes now; a split Unicode character can finish in the next block.
        pending += decode(value.subarray(start), true);
      }
    }
    pending += decode();
    if (pending.length) throw invalid("Truncated NDJSON record.");
    if (!terminal) throw new DeliveryFailure("missing_terminal", "Experiment stream ended without a terminal event.");
    yield terminal;
  } finally {
    try { if (!eof) await reader.cancel().catch(() => undefined); }
    finally { reader.releaseLock(); }
  }
}
