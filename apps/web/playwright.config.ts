import { defineConfig } from "@playwright/test";

// Runs against the full stack started with `make up` (docs/plan/08 §4).
export default defineConfig({
  testDir: "./e2e",
  use: { baseURL: process.env.AM_BASE_URL ?? "http://localhost:8080" },
});
