import type { IncomingMessage, ServerResponse } from "node:http";
import react from "@vitejs/plugin-react";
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

export default defineConfig({
  base: "./",
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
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
