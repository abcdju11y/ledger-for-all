const { defineConfig, devices } = require('@playwright/test');

module.exports = defineConfig({
  testDir: './tests/e2e',
  fullyParallel: true,
  reporter: [['list'], ['json', { outputFile: process.env.E2E_LIVE_GROQ === '1' ? 'logs/groq-playwright-results.json' : 'logs/playwright-results.json' }]],
  webServer: { command: 'python3 server.py', url: 'http://127.0.0.1:8000/healthz', reuseExistingServer: !process.env.CI, timeout: 30000 },
  use: {
    ...devices['Desktop Chrome'],
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
  },
});
