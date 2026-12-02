/* T-241 截图脚本（临时，验收后删除）：三态 + 修前/修后，同一状态「从没同步过」 */
import { chromium } from '@playwright/test';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';

const BASE = 'http://localhost:5200';
const OUT_DIR = fileURLToPath(new URL('../../docs/audit/t241/', import.meta.url));
fs.mkdirSync(OUT_DIR, { recursive: true });
const outPath = (name) => OUT_DIR.replace(/[\\/]$/, '') + '/' + name + '.png';

const idleProgress = {
  isRunning: false, total: 0, completed: 0, success: 0, failed: 0, skipped: 0,
  phase: 'idle', current_category: '', started_at: null, details: [],
};
const statusBody = (over = {}) => ({
  platform: 'fanqie', isRunning: false, lastSyncAt: null, nextSyncAt: null,
  syncFrequency: '6hours', isAutoSync: true, progress: null,
  last_sync_error: null, last_sync_at: null, last_sync_attempt_at: null,
  last_sync_success_at: null, consecutive_failures: 0, ...over,
});

const shots = [];
async function shot(browser, name, { progress = idleProgress, status = {}, clickSync = false, waitMs = 3000 }) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  await page.route('**/api/v1/ranking/sync/progress*', (r) =>
    r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(progress) }));
  await page.route('**/api/v1/ranking/sync/status*', (r) =>
    r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(statusBody(status)) }));
  await page.route('**/api/v1/ranking/sync/now*', (r) =>
    r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ success: true, message: '', totalCategories: 0, successCount: 0, failCount: 0, duration: 0 }) }));

  await page.goto(BASE + '/market', { waitUntil: 'domcontentloaded', timeout: 60000 });
  await page.waitForSelector('[data-testid="market-sync-now"]', { timeout: 60000 });
  if (clickSync) {
    await page.getByTestId('market-sync-now').click();
  }
  await page.waitForTimeout(waitMs);
  const barCount = await page.locator('[data-testid="sync-outcome-notice"]').count();
  const errCount = await page.locator('[data-testid="sync-progress-error"]').count();
  await page.screenshot({ path: outPath(name), clip: { x: 0, y: 0, width: 1440, height: 240 } });
  shots.push({ name, bar: barCount, error: errCount });
  console.log(name, '| 黄条:', barCount, '| 失败行:', errCount);
  await page.close();
}

const browser = await chromium.launch({ channel: 'chrome' });
const mode = process.argv[2] || 'after';
if (mode === 'before') {
  // 修前：把判据改回 phase !== 'done' 后跑这一条（同一状态：从没同步过）
  await shot(browser, 't241-before-never-synced', {});
} else if (mode === 'c') {
  // 真失败：last_sync_error 要等第 30 秒那次 fetchSyncStatus 才进来（页面只挂了 30s 定时器）
  await shot(browser, 't241-after-c-failed', {
    status: { last_sync_error: 'HTTP 500: Internal Server Error at /ranking/sync/now' },
    waitMs: 33000,
  });
} else {
  await shot(browser, 't241-after-a-never-synced', {});
  await shot(browser, 't241-after-b-not-advanced', { clickSync: true, waitMs: 5000 });
}
await browser.close();
console.log('DONE');
