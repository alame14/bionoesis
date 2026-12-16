import { useState } from "react";
import { buildDiagnostic } from "./diagnostic";
import type { State } from "./useExperiment";
import { download } from "../components/Results";

export function useLiveDiagnostic(state: State) {
  const [failedExport, setFailedExport] = useState<State["end"]>();
  if (!state.end) return undefined;
  function exportDiagnostic() {
    try {
      const data = buildDiagnostic(state);
      if (!data) return;
      const id = data.server.experiment_id;
      download(data, `bionoesis-diagnostic${id ? `-${id}` : ""}.json`);
      setFailedExport(undefined);
    } catch { setFailedExport(state.end); }
  }
  return { download: exportDiagnostic, failed: failedExport === state.end };
}
