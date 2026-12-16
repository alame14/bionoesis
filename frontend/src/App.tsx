import { useState } from "react";
import { ExperimentForm, initial } from "./components/ExperimentForm";
import { ExperimentWorkspace } from "./components/ExperimentWorkspace";
import { useLiveDiagnostic } from "./experiment/useLiveDiagnostic";
import { Pipeline } from "./components/Pipeline";
import { useLiveExperiment } from "./experiment/useLiveExperiment";
import { describeEnd } from "./experiment/diagnostic";

export default function App() {
  const [draft, change] = useState(initial);
  const { state, availability, active, caps, capsError, ready, run, stop } = useLiveExperiment();
  const diagnostic = useLiveDiagnostic(state);
  return <ExperimentWorkspace {...{ state, draft, availability, active, ready }}
    controls={<ExperimentForm {...{ draft, change, ready, active, run, stop }} capabilities={caps} stopping={state.status === "Cancellation requested"} />}
    banner={capsError && <p role="status">Compatible streaming capabilities are unavailable.</p>}
    progress={<Pipeline progress={state.progress} mode={state.request?.mode} ended={!!state.request && !active} />}
    failure={describeEnd(state.end)} diagnostic={diagnostic}
    footer={<>BioNoesis {caps?.software_version} · Local demonstrator</>} />;
}
