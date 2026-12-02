/* 临时视觉抽查脚本：截取关键页面 PNG（第二阶段视觉验证用，验收后删除） */
import { chromium } from '@playwright/test';

const BASE = 'http://localhost:5200';
const pages = [
  { name: 'bookshelf', url: '/' },
  { name: 'settings', url: '/settings' },
  { name: 'model-config', url: '/ai/models' },
  { name: 'materials', url: '/materials' },
  { name: 'inspiration', url: '/inspirations' },
];

const browser = await chromium.launch({ channel: 'chrome' });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
await page.route('**/api/ai/model-config', route =>
  route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: { models: [], defaultModelId: null } }) })
);
for (const p of pages) {
  try {
    await page.goto(BASE + p.url, { waitUntil: 'networkidle', timeout: 30000 });
    await page.waitForTimeout(1200);
    await page.screenshot({ path: `e2e/tmp-${p.name}.png`, fullPage: false });
    console.log('OK', p.url);
  } catch (e) {
    console.log('FAIL', p.url, String(e).slice(0, 120));
  }
}
await browser.close();
console.log('done');