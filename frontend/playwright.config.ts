import { defineConfig, devices } from '@playwright/test'
import { resolve } from 'node:path'

// Locally, reuse the installed Chrome instead of downloading Playwright's browser build.
const channel = process.env.CI ? {} : { channel: 'chrome' }
const py = process.platform === 'win32' ? `"${resolve('../backend/.venv/Scripts/python.exe')}"` : 'python'

/** Starts a throwaway backend (fresh SQLite file) and the Vite dev server, then runs the e2e specs. */
export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: { baseURL: 'http://localhost:5174', trace: 'retain-on-failure' },
  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'], ...channel } },
    { name: 'mobile', use: { ...devices['Pixel 7'], ...channel } },
  ],
  webServer: [
    {
      command: `${py} -c "import os,subprocess,sys; os.chdir('../backend'); os.path.exists('e2e.db') and os.remove('e2e.db'); subprocess.run([sys.executable,'-m','alembic','upgrade','head'],check=True); sys.exit(subprocess.call([sys.executable,'-m','uvicorn','app.main:app','--port','8001']))"`,
      env: { CODEFORGE_DATABASE_URL: 'sqlite:///./e2e.db', CODEFORGE_AUTH_RATE_LIMIT_PER_MINUTE: '1000', CODEFORGE_CORS_ORIGINS: '["http://localhost:5174"]' },
      url: 'http://localhost:8001/api/health',
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      command: 'npx vite --port 5174 --strictPort --bypass-lock',
      env: { VITE_DEV_API_TARGET: 'http://localhost:8001' },
      url: 'http://localhost:5174',
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
})
