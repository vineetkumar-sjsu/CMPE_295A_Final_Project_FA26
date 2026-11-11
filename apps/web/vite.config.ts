/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Optional: `AM_WEB_API_TARGET=http://localhost:8080 npm run preview` serves the built SPA on
// :4173 and proxies /api and /sandbox to a running stack, so Playwright can test this checkout
// without replacing the stack's web container. Dev and build are unaffected.
const apiTarget = process.env.AM_WEB_API_TARGET;

// Dev server runs behind the Caddy proxy on http://localhost:8080 (same origin as /api).
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: true,
    port: 5173,
    strictPort: true,
    hmr: { clientPort: 8080 },
  },
  preview: apiTarget
    ? { port: 4173, strictPort: true, proxy: { "/api": apiTarget, "/sandbox": apiTarget } }
    : undefined,
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["src/test/setup.ts"],
  },
});
