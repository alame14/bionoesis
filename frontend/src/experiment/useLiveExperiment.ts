import { useCallback, useEffect, useRef, useState } from "react";
import type { Capabilities } from "../contracts";
import { live } from "../providers/live";
import type { LiveProvider } from "../providers/types";
import { useExperiment } from "./useExperiment";

type Availability = "Checking API" | "API available" | "API busy" | "API unavailable";

export function useLiveExperiment(provider: LiveProvider = live) {
  const [availability, availabilityChanged] = useState<Availability>("Checking API");
  const [caps, setCaps] = useState<Capabilities>();
  const [capsError, setCapsError] = useState(false);
  const [epoch, setEpoch] = useState(0);
  const admission = useRef(false);
  const healthLost = useRef(false);
  const generation = useRef(0);
  const refresh = useCallback(() => {
    generation.current++;
    admission.current = false;
    setCaps(undefined);
    if (!healthLost.current) availabilityChanged("Checking API");
    setEpoch(value => value + 1);
  }, []);

  useEffect(() => {
    let active = true;
    const owner = generation.current;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function check() {
      try {
        const info = await provider.health(AbortSignal.any([controller.signal, AbortSignal.timeout(4000)]));
        if (active && owner === generation.current) {
          healthLost.current = false;
          availabilityChanged(info.busy ? "API busy" : "API available");
          admission.current = !info.busy;
        }
      } catch {
        if (active && owner === generation.current) {
          healthLost.current = true;
          setCaps(undefined);
          availabilityChanged("API unavailable");
          admission.current = false;
        }
      } finally { if (active && owner === generation.current) timer = setTimeout(check, 2000); }
    }
    void check();
    return () => { active = false; clearTimeout(timer); controller.abort(); };
  }, [provider, epoch]);
  const unavailable = availability === "API unavailable";
  useEffect(() => {
    if (unavailable) return;
    let active = true;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const data = await provider.capabilities(AbortSignal.any([controller.signal, AbortSignal.timeout(4000)]));
        if (active && !healthLost.current) { setCaps(data); setCapsError(!data.streaming.available); }
      } catch {
        if (active) { setCapsError(true); setCaps(undefined); timer = setTimeout(load, 5000); }
      }
    }
    void load();
    return () => { active = false; clearTimeout(timer); controller.abort(); };
  }, [provider, epoch, unavailable]);

  const execution = useExperiment(provider, { canRun: () => admission.current && Boolean(caps?.streaming.available), settled: refresh });
  return { ...execution, availability, caps, capsError,
    ready: availability === "API available" && Boolean(caps?.streaming.available) && !execution.active };
}
