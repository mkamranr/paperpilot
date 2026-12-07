import { defineConfig } from "@playwright/test";

// Runs against a live stack: `docker compose up` (BASE_URL=http://localhost:8080)
// or the dev servers (default http://localhost:5173).
export default defineConfig({
  testDir: "./e2e",
  timeout: 30_000,
  use: { baseURL: process.env.BASE_URL ?? "http://localhost:5173", trace: "retain-on-failure" },
  reporter: [["list"]],
});
