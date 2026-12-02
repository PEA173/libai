import { chromium } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';

const BASE_URL = process.env.VITE_URL || 'http://localhost:5200';
const OUT_DIR = resolve(process.cwd(), '..', 'docs', 'audit', 'screenshots');
mkdirSync(OUT_DIR, { recursive: true });

const shot = async (page, name) => {
  const path = resolve(OUT_DIR, name);
  await page.screenshot({ path, fullPage: false });
  console.log('SHOT ' + path);
};

(async () => {
  const browser = await chromium.launch({ channel: 'chrome' });
  const page = await browser.newPage({ viewport: { width: 1000, height: 750 } });

  console.log('Loading page:', `${BASE_URL}/t464-card-harness.html`);
  await page.goto(`${BASE_URL}/t464-card-harness.html`, { waitUntil: 'load' });
  await page.waitForTimeout(1500);

  // 1. 默认折叠态截图
  await shot(page, 't464-tool-card-collapsed.png');

  // 2. 点击展开错误步骤卡片
  const errorCards = page.locator('[data-testid="execution-process-error-summary"]');
  if (await errorCards.count() > 0) {
    await errorCards.first().click();
    await page.waitForTimeout(500);
    // 展开步骤详情
    const expandStepBtn = page.locator('text=展开明细');
    if (await expandStepBtn.count() > 0) {
      await expandStepBtn.first().click();
      await page.waitForTimeout(500);
    }
  }

  // 3. 展开态截图
  await shot(page, 't464-tool-card-expanded.png');

  await browser.close();
  console.log('ALL SHOTS FINISHED');
})();
