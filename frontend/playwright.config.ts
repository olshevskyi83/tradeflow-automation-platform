import { defineConfig, devices } from '@playwright/test'

// Regression runs set PLAYWRIGHT_EVIDENCE_RUN_DIR so browser evidence never overwrites sealed history.
const runDir = process.env.PLAYWRIGHT_EVIDENCE_RUN_DIR
const resultsFile =
  process.env.PLAYWRIGHT_JSON_OUTPUT_NAME ||
  (runDir ? `${runDir}/playwright-results.json` : '../evidence/phase-03-playwright-results.json')

export default defineConfig({
  testDir: './e2e',
  timeout: 60000,
  use: { ...devices['Desktop Chrome'], baseURL: 'http://127.0.0.1:3020', trace: 'retain-on-failure', screenshot: 'only-on-failure' },
  reporter: [['list'], ['json', { outputFile: resultsFile }]],
})
