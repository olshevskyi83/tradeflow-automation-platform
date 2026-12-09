import { defineConfig, devices } from '@playwright/test'

// Temporary Phase 12 acceptance configuration: isolated E2E stack on port 3030.
const runDir = process.env.PLAYWRIGHT_EVIDENCE_RUN_DIR ?? '/tmp/phase12-e2e-run'
const resultsFile = `${runDir}/playwright-results.json`

export default defineConfig({
  testDir: './e2e',
  timeout: 60000,
  use: {
    ...devices['Desktop Chrome'],
    baseURL: 'http://127.0.0.1:3030',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  reporter: [['list'], ['json', { outputFile: resultsFile }]],
})
