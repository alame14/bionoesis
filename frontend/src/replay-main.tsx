import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { ReplayApp } from "./components/ReplayApp";
import { createReplaySource } from "./providers/replay";
import "./styles.css";

const source = createReplaySource(new URL(import.meta.env.BASE_URL, window.location.origin));
createRoot(document.getElementById("root")!).render(<StrictMode><ReplayApp source={source} /></StrictMode>);
