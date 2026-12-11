import { chromium } from 'playwright';
const BASE = 'http://localhost:5200';
const b = await chromium.launch({ channel: 'chrome' });
const p = await (await b.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
const j = await (await p.request.get(`${BASE}/api/novel/list`)).json();
await p.goto(`${BASE}/chapters/${j?.data?.novels?.[0]?.id}`, { waitUntil: 'domcontentloaded' });
await p.locator('[aria-label="打开AI成文工作台"]').waitFor({ timeout: 40000 });
await p.waitForTimeout(2500);
const before = await p.evaluate(() => ({ seg: document.querySelectorAll('.ant-segmented').length, wb: !!document.querySelector('[class*=workbench]'), text: (document.querySelector('.ds-workspace')?.textContent || '').includes('成文工作台') }));
await p.locator('[aria-label="打开AI成文工作台"]').click();
await p.waitForTimeout(3000);
const after = await p.evaluate(() => {
  const segs = [...document.querySelectorAll('.ant-segmented')].map((s) => (s.textContent || '').trim().slice(0, 40));
  const labels = [...document.querySelectorAll('.ant-segmented-item-label')].map((e) => e.textContent.trim());
  return { segs, labels, hasOutline: labels.includes('大纲管理') };
});
console.log('点击前 =', JSON.stringify(before));
console.log('点击后 =', JSON.stringify(after));
await b.close();
