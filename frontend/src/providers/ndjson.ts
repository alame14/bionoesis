import { streamEvent, type QueryRequest, type StreamEvent } from "../contracts";

export async function* readExperiment(body: ReadableStream<Uint8Array>, request: QueryRequest): AsyncGenerator<StreamEvent> {
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let pending = "", id: string | undefined, sequence = 0, answer = "";
  let terminal: StreamEvent | undefined;
  let eof = false;
  try {
    while (!eof) {
      const { value, done } = await reader.read();
      eof = done;
      pending += decoder.decode(value, { stream: !done });
      let end: number;
      while ((end = pending.indexOf("\n")) >= 0) {
        const line = pending.slice(0, end);
        pending = pending.slice(end + 1);
        let event: StreamEvent;
        try {
          event = streamEvent.parse(JSON.parse(line));
        } catch {
          throw new Error("Invalid NDJSON record or incompatible event schema.");
        }
        if (terminal || event.sequence !== ++sequence || (sequence === 1) !== (event.type === "started")
            || (id && event.experiment_id !== id)) throw new Error("Inconsistent experiment event order or identity.");
        id = event.experiment_id;
        if (event.type === "started" && event.data.mode !== request.mode) throw new Error("Unexpected execution mode.");
        if (event.type === "chunk") answer += event.data.text;
        if (event.type === "completed") {
          const result = event.data.result;
          if (event.data.delivery.provider !== "live" || result.experiment_id !== id || result.mode !== request.mode
              || result.question !== request.question || result.protein.input !== request.protein
              || !result.configuration.generation.stream || (result.answer ?? "") !== answer) {
            throw new Error("Final public result does not match the delivered experiment.");
          }
          terminal = event;
        } else if (event.type === "error") {
          if (event.data.experiment_id !== id) throw new Error("Unexpected terminal error identity.");
          terminal = event;
        } else yield event;
      }
    }
    if (pending.length || !terminal) throw new Error("Incomplete experiment stream.");
    yield terminal;
  } finally {
    try { if (!eof) await reader.cancel(); }
    finally { reader.releaseLock(); }
  }
}
