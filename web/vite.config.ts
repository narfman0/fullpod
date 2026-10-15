/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": "http://localhost:8484",
      "/ws": { target: "ws://localhost:8484", ws: true },
    },
  },
  // `npm run test` (docs/web-tests.md): the build's own config, so a test sees
  // the module graph the build does. Tests sit next to what they test.
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["src/test/setup.ts"],
    // A stylesheet imported `?raw` is its text (a test reading a rule jsdom
    // can't lay out); a plain `import "./x.css"` stays an empty module.
    css: { include: [/\.css\?raw$/] },
  },
});
