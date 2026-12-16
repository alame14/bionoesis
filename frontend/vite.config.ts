import { readFileSync, realpathSync } from "node:fs";
import type { IncomingMessage, ServerResponse } from "node:http";
import { resolve } from "node:path";
import react from "@vitejs/plugin-react";
import type { ConfigEnv, Plugin, UserConfig } from "vite";
import { defineConfig } from "vitest/config";

function isExperimentStream(request: IncomingMessage) {
  return request.method === "POST" && request.url?.split("?")[0] === "/api/v1/query/stream";
}

function interruptResponse(response: ServerResponse) {
  if (response.destroyed || response.writableEnded) return;
  if (response.headersSent) {
    // Ending normally would turn a broken upstream body into a clean HTTP EOF.
    response.destroy();
    return;
  }
  for (const header of response.getHeaderNames()) response.removeHeader(header);
  response.writeHead(502, "Bad Gateway", { "Content-Type": "text/plain" }).end();
}

const loopback = { host: "127.0.0.1", port: 5173, strictPort: true };

export function replayBuild() {
  let catalogueDir: string;
  return {
    name: "bionoesis-replay",
    apply: "build",
    configResolved(config) {
      catalogueDir = resolve(realpathSync(config.root), "public/replay");
    },
    transformIndexHtml: {
      order: "pre",
      handler(html: string) {
        const liveEntry = 'src="/src/main.tsx"';
        if (!html.includes(liveEntry)) throw new Error("Missing Live entry in index.html.");
        return html.replace(liveEntry, 'src="/src/replay-main.tsx"');
      },
    },
    generateBundle() {
      function readCatalogueFile(name: string) {
        const path = resolve(catalogueDir, name);
        if (realpathSync(path) !== path) throw new Error(`Unexpected linked Replay file: ${name}`);
        return readFileSync(path);
      }
      const manifest = readCatalogueFile("manifest.json");
      const { experiments } = JSON.parse(manifest.toString("utf8")) as { experiments?: { experiment_id?: unknown }[] };
      const ids = Array.isArray(experiments) ? experiments.map(entry => entry?.experiment_id) : [];
      const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
      if (ids.length !== 8 || new Set(ids).size !== 8 || !ids.every(id => typeof id === "string" && uuid.test(id))) {
        throw new Error("Replay packaging requires eight distinct catalogue UUIDs.");
      }
      // Emit only the named catalogue files, not a recursive copy of public/.
      this.emitFile({ type: "asset", fileName: "replay/manifest.json", source: manifest });
      for (const name of ["ATTRIBUTIONS.md", ...ids.map(id => `${id}.json`)]) {
        this.emitFile({ type: "asset", fileName: `replay/${name}`, source: readCatalogueFile(name) });
      }
    },
  } satisfies Plugin;
}

export const liveConfig = defineConfig({
  base: "./",
  publicDir: false,
  plugins: [react()],
  server: {
    ...loopback,
    proxy: { "/api": {
      target: "http://127.0.0.1:8000",
      changeOrigin: true,
      configure(proxy) {
        proxy.on("proxyRes", (upstream, request, response) => {
          if (!isExperimentStream(request)) return;
          function interruptIfIncomplete() {
            if (!upstream.complete) interruptResponse(response);
          }
          upstream.on("error", interruptIfIncomplete);
          upstream.once("close", interruptIfIncomplete);
        });
        proxy.on("error", (_error, request, response) => {
          // Leave connection failures before headers to Vite's normal 502 path.
          if (isExperimentStream(request) && "writeHead" in response && response.headersSent) {
            interruptResponse(response);
          }
        });
      },
    } },
  },
  test: { environment: "jsdom", setupFiles: ["./tests/setup.ts"] },
});

export default defineConfig(({ mode }: ConfigEnv): UserConfig => mode === "replay" ? {
  base: "/bionoesis/",
  publicDir: false,
  appType: "mpa",
  plugins: [react(), replayBuild()],
  build: { outDir: "build/replay" },
  server: loopback,
  preview: { host: "127.0.0.1", port: 4173, strictPort: true },
} : liveConfig);
