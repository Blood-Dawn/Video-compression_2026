import { defineConfig } from "vitest/config";

// Separate from vite.config.js on purpose: vitest here only needs to run
// unit tests (the Edge Function's logic.ts in node, and the React
// components in jsdom). It does not need the Vite dev/build settings, so
// `npm run build` never picks up test-only settings by accident.
export default defineConfig({
  esbuild: { jsx: "automatic" },
  test: {
    environment: "node",
    environmentMatchGlobs: [["src/**", "jsdom"]],
    include: ["src/**/*.test.{js,jsx,ts,tsx}", "supabase/**/*.test.ts"],
  },
});
