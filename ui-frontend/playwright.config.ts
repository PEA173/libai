import { defineConfig, devices } from '@playwright/test';

/** E2E_ISOLATED=1 时由 globalSetup 自己起后端 + dev server，这里就不能再抢 */
const ISOLATED = process.env.E2E_ISOLATED === '1';
// 端口必须在配置文件里算：playwright.config 先于 globalSetup 求值，
// 在 globalSetup 里再写 process.env.E2E_BASE_URL 已经来不及了。
const FRONT_PORT = Number(process.env.E2E_FRONT_PORT) || 5300;
const BASE_URL = ISOLATED ? `http://127.0.0.1:${FRONT_PORT}` : 'http://localhost:5200';

export default defineConfig({
  testDir: './e2e',
  globalSetup: ISOLATED ? './e2e/isolatedStack.ts' : undefined,
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  workers: 1,
  reporter: 'list',
  // 隔离模式下 dev server 是全新起的，没有依赖预打包缓存，
  // 第一条用例的冷编译实测会顶破默认 30s。只抬超时，不抬任何断言。
  timeout: ISOLATED ? 90_000 : 30_000,
  use: {
    baseURL: BASE_URL,
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
    video: 'on',
  },
  // 隔离模式下 dev server 由 globalSetup 拉起并负责回收，这里再开一个会撞端口
  webServer: ISOLATED
    ? undefined
    : {
        command: 'npm run dev',
        url: 'http://localhost:5200',
        reuseExistingServer: !process.env.CI,
      },
  projects: [
    {
      name: 'chromium',
      use: { 
        ...devices['Desktop Chrome'],
        channel: 'chrome',
      },
    },
  ],
});
