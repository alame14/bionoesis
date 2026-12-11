import { useState, type ReactNode } from "react";

export const phases = ["Preparation", "Knowledge retrieval", "Semantic processing", "Context construction", "Generation"] as const;
export const metricLabels = ["Pipeline duration", "First token", "Generated tokens", "Structured evidence", "Documentary evidence"];
const tabs = ["Structured knowledge", "Documents", "Context & prompt", "Metrics"] as const;
export type Tab = typeof tabs[number];

export function Header({ status }: { status: string }) {
  return <header><svg aria-hidden="true" width="48" height="48" viewBox="0 0 48 48" fill="#6ee7dc" stroke="#6ee7dc">
    <path d="M5 23 22 17 32 30 43 23 M22 17 26 5 M32 30 19 43" fill="none" strokeWidth="2"/>
    {[[5,23],[22,17],[32,30],[43,23],[26,5],[19,43]].map(([x,y]) => <circle key={x} cx={x} cy={y} r="3.5"/>)}
  </svg><div className="brand"><h1>BioNoesis</h1>Biological Knowledge Explorer</div>
    <span className="badge">Live</span><span role="status" title="BioNoesis process and worker availability only">{status}</span>
    <a href="https://github.com/alame14/bionoesis" target="_blank" rel="noopener noreferrer">GitHub ↗</a></header>;
}

export function Inspector({ children, download, diagnostic }: {
  children?: (tab: Tab) => ReactNode; download?: () => void; diagnostic?: boolean;
}) {
  const [tab, select] = useState<Tab>(tabs[0]);
  return <section className={`card inspector ${children ? "populated" : ""}`} aria-label="Knowledge inspector">
    <div className="tabbar"><div role="tablist" aria-label="Knowledge inspector">
      {tabs.map((name, i) => <button key={name} type="button" role="tab" id={`tab-${i}`} aria-controls="panel"
        aria-selected={tab === name} tabIndex={tab === name ? 0 : -1} onClick={() => select(name)}
        onKeyDown={e => {
          const next = { ArrowRight: (i+1)%4, ArrowLeft: (i+3)%4, Home: 0, End: 3 }[e.key];
          if (next === undefined) return;
          e.preventDefault(); select(tabs[next]); document.getElementById(`tab-${next}`)?.focus();
        }}>{name}</button>)}
    </div><button disabled={!download} onClick={download}>{diagnostic ? "Download diagnostic JSON" : "Download JSON"}</button></div>
    <div id="panel" role="tabpanel" aria-labelledby={`tab-${tabs.indexOf(tab)}`} tabIndex={0}>
      {children ? children(tab) : <p className="empty">Retrieved knowledge will appear here.</p>}
    </div></section>;
}
