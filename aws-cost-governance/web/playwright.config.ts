import path from "node:path"
import { defineConfig, devices } from "@playwright/test"

// Smoke test against the real FastAPI server in DEMO mode, with an isolated config + data folder
// (never the user's config.json or costgov.db). Port 8599 so a running dashboard on 8501 is not disturbed.
const ROOT = path.resolve(import.meta.dirname, "..")
const TMP = path.join(import.meta.dirname, "e2e", ".tmp")
const PY = process.platform === "win32" ? path.join(ROOT, "venv", "Scripts", "python.exe") : path.join(ROOT, "venv", "bin", "python")
const PORT = 8599

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: {
    ...devices["Desktop Chrome"],
    baseURL: `http://127.0.0.1:${PORT}`,
    viewport: { width: 1440, height: 900 },
    reducedMotion: "reduce", // charts render without animation -> complete, deterministic screenshots
  },
  webServer: {
    command: `"${PY}" -m costgov.api`,
    cwd: ROOT,
    url: `http://127.0.0.1:${PORT}/api/meta`,
    reuseExistingServer: false,
    timeout: 120_000,
    env: {
      COSTGOV_PORT: String(PORT),
      COSTGOV_CONFIG: path.join(TMP, "config.json"), // missing file -> defaults -> demo mode
      COSTGOV_DATA_DIR: path.join(TMP, "data"),
      COSTGOV_LOG_DIR: path.join(TMP, "logs"),
    },
  },
})
