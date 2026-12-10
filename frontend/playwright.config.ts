import { defineConfig } from '@playwright/test';

const baseURL = `http://127.0.0.1:${process.env.ARCHITECT_UI_PORT ?? 5173}`;

export default defineConfig({
  testDir: './tests',
  outputDir: process.env.PLAYWRIGHT_OUTPUT_DIR ?? 'test-results',
  timeout: 200_000,
  expect: { timeout: 15_000 },
  use: {
    baseURL,
    channel: process.env.PLAYWRIGHT_CHANNEL || undefined,
    trace: 'retain-on-failure',
  },
  webServer: {
    command: process.env.ARCHITECT_TEST_PREVIEW ? 'npm run preview' : 'npm run dev',
    url: baseURL,
    reuseExistingServer: false,
    timeout: 45_000,
  },
});
