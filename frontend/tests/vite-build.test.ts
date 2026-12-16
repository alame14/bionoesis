// @vitest-environment node
import { readFileSync } from "node:fs";
import { expect, test } from "vitest";
import config, { liveConfig, replayBuild } from "../vite.config";

test("keeps the default Live output relative with its local development proxy but no public files", () => {
  const live = config({ command: "build", mode: "production" });
  expect(live).toBe(liveConfig);
  expect(live.base).toBe("./");
  expect(live.build?.outDir ?? "dist").toBe("dist");
  expect(live.publicDir).toBe(false);
  expect(live.server?.proxy?.["/api"]).toMatchObject({ target: "http://127.0.0.1:8000" });
});

test("builds and previews Replay under a separate prefix without the Live entry, proxy or public directory copy", () => {
  const replay = config({ command: "build", mode: "replay" });
  expect(replay.base).toBe("/bionoesis/");
  expect(replay.build?.outDir).toBe("build/replay");
  expect(replay.publicDir).toBe(false);
  expect(replay.server?.proxy).toBeUndefined();
  const preview = config({ command: "serve", mode: "replay", isPreview: true });
  expect(preview.preview).toMatchObject({ host: "127.0.0.1", strictPort: true });
  expect(preview.preview?.proxy).toBeUndefined();
  expect(preview.server?.proxy).toBeUndefined();
  const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
  expect(html).toContain('src="/src/main.tsx"');
  const replayHtml = replayBuild().transformIndexHtml.handler(html);
  expect(replayHtml).toContain('src="/src/replay-main.tsx"');
  expect(replayHtml).not.toContain('src="/src/main.tsx"');
});
