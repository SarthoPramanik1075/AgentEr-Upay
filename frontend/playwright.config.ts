import path from "node:path";
import { defineConfig, devices } from "@playwright/test";

// End-to-end: a real API (fresh SQLite database) and a production build of the web app, on their own ports so they
// never touch the dev servers. Tests share one database and clock, so they run one at a time.
const API_PORT = Number(process.env.E2E_API_PORT || 8030);
const WEB_PORT = Number(process.env.E2E_WEB_PORT || 3030);
const API = `http://localhost:${API_PORT}`;
const WEB = `http://localhost:${WEB_PORT}`;
const PY = process.env.E2E_PYTHON || path.resolve("../backend/.venv/bin/python");
const VAR = path.resolve(".e2e-var");

export default defineConfig({
  testDir: "tests/e2e",
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  timeout: 60_000,
  expect: { timeout: 15_000 },
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { baseURL: WEB, trace: "retain-on-failure", screenshot: "only-on-failure", ...devices["Desktop Chrome"] },
  webServer: [
    {
      command: `rm -rf "${VAR}" && mkdir -p "${VAR}" && cd ../backend && UPAY_VAR_DIR="${VAR}" UPAY_CORS=${WEB} ` +
        `UPAY_LOG_LEVEL=WARNING "${PY}" -m uvicorn app.main:app --port ${API_PORT}`,
      url: `${API}/ready`,
      timeout: 240_000,
      reuseExistingServer: false,
    },
    {
      command: process.env.E2E_SKIP_BUILD ? `npx next start -p ${WEB_PORT}` : `npx next build && npx next start -p ${WEB_PORT}`,
      env: { NEXT_PUBLIC_API_URL: API, NEXT_DIST_DIR: ".next-e2e" },
      url: `${WEB}/login`,
      timeout: 400_000,
      reuseExistingServer: false,
    },
  ],
  metadata: { api: API },
});
