import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "e2e",
  timeout: 240_000, // Includes real Gemini calls.
  use: {
    baseURL: process.env.BASE_URL ?? "http://localhost:3000",
    channel: "chrome", // Uses the installed Chrome.
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
});
