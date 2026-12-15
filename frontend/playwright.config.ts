import { defineConfig, devices } from "@playwright/test";

// E2E_BASE_URL points at an already running dashboard (local check against your own servers).
// Without it, Playwright starts the API and a production build of the dashboard itself (CI).
const external = process.env.E2E_BASE_URL;
const apiPort = Number(process.env.E2E_API_PORT ?? 8765);
const webPort = Number(process.env.E2E_WEB_PORT ?? 3200);

export default defineConfig({
  testDir: "./e2e",
  timeout: 90_000,
  expect: { timeout: 30_000 },
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["list"]] : "list",
  use: {
    baseURL: external ?? `http://127.0.0.1:${webPort}`,
    trace: "retain-on-failure",
    ...(process.env.E2E_BROWSER_CHANNEL ? { channel: process.env.E2E_BROWSER_CHANNEL } : {}),
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } }],
  webServer: external
    ? undefined
    : [
        {
          command: `python -m uvicorn retryguard.api.app:app --host 127.0.0.1 --port ${apiPort}`,
          cwd: "..",
          url: `http://127.0.0.1:${apiPort}/health`,
          env: { APP_ENV: "development", RETRYGUARD_RESULTS_DIR: "e2e-results" },
          reuseExistingServer: !process.env.CI,
          timeout: 60_000,
        },
        {
          command: `npm run start -- -p ${webPort}`,
          url: `http://127.0.0.1:${webPort}`,
          env: { RETRYGUARD_API_URL: `http://127.0.0.1:${apiPort}` },
          reuseExistingServer: !process.env.CI,
          timeout: 120_000,
        },
      ],
});
