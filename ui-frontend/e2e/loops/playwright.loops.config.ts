/**
 * T-446 功能闭环测试的 Playwright 配置。
 *
 * 与主配置的区别（刻意不合并，避免把 36 条既有 e2e 的语义搅进来）：
 *   · 只收 e2e/loops/*.loop.spec.ts；
 *   · 串行（workers=1）——闭环会写真实数据库，并行会互相踩；
 *   · 不用 webServer：后端 8000 / 前端 5200 由开发环境常驻，本单不负责拉起；
 *   · 报告器是本文件旁边的 report/loopsReporter.ts，输出「用例 | 结果 | 耗时 | 失败原因」表
 *     并写 docs/audit/loops-report.md。
 */
import { defineConfig, devices } from '@playwright/test';
import { BASE_URL, ARTIFACT_DIR } from './lib/paths';

export default defineConfig({
  testDir: '.',
  testMatch: /.*\.loop\.spec\.ts$/,
  // 自己起一套闭环栈（后端 8124 + dev server 5301 + 全新数据目录），跑完拆掉；
  // 不复用在跑的开发栈，理由见 stack.ts 文件头。
  globalSetup: './stack.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: true,
  timeout: 180_000,
  expect: { timeout: 20_000 },
  reporter: [['list'], ['./report/loopsReporter.ts']],
  outputDir: ARTIFACT_DIR + '/test-results',
  use: {
    ...devices['Desktop Chrome'],
    // 全局面板是右侧抽屉，默认 1280x720 下输入卡会被挤到视口外（实测点不到发送）
    viewport: { width: 1680, height: 1000 },
    baseURL: BASE_URL,
    channel: 'chrome',
    trace: 'off',
    screenshot: 'only-on-failure',
    video: 'off',
    // 桩与页面不同源（请求被改道到 127.0.0.1:8871），
    // 桩自己回了 CORS 头；这里再关掉 web security 只是给跨源 SSE 兜底，
    // 不影响被测页面自身的同源策略之外的东西。
    launchOptions: { args: ['--disable-web-security', '--disable-features=IsolateOrigins,site-per-process'] },
  },
  projects: [{ name: 'loops', use: {} }],
});
