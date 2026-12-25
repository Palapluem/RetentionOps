import { randomUUID } from "node:crypto";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { defineConfig, devices } from "@playwright/test";

const root = resolve(process.cwd(), "../..");
const dataRoot = resolve(tmpdir(), `retentionops-e2e-${randomUUID()}`);
const liveAI = process.env.RETENTIONOPS_LIVE_AI === "1";
if (liveAI && process.env.CI) throw new Error("Local inference is not a CI dependency");

export default defineConfig({
  testDir: liveAI ? "./local-tests" : "./tests",
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  workers: 2,
  reporter: [["list"], ["html", { open: "never" }]],
  globalSetup: "./tests/setup.ts",
  metadata: { dataRoot },
  use: { baseURL: "http://127.0.0.1:3100", trace: liveAI ? "off" : "retain-on-failure" },
  // Use full headless Chromium on macOS: the standalone shell can stall animation
  // frames and prevent Playwright from checking whether click targets are stable.
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        channel: process.platform === "darwin" ? "chromium" : undefined,
      },
    },
  ],
  webServer: [
    {
      command: "python -m uvicorn retentionops.api:app --host 127.0.0.1 --port 8100",
      cwd: root,
      url: "http://127.0.0.1:8100/health",
      env: {
        RETENTIONOPS_ROOT: dataRoot,
        // Only the explicit local drill can reach an installed model.
        RETENTIONOPS_OLLAMA_URL: liveAI ? "http://127.0.0.1:11434" : "",
        RETENTIONOPS_OLLAMA_MODEL: "qwen3:4b-instruct",
      },
      reuseExistingServer: false,
    },
    {
      command: "npm run start",
      url: "http://127.0.0.1:3100",
      env: {
        RETENTIONOPS_API_URL: "http://127.0.0.1:8100",
        NEXT_TELEMETRY_DISABLED: "1",
        PORT: "3100",
      },
      reuseExistingServer: false,
    },
  ],
});
