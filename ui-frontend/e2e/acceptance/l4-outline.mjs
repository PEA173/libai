// L4：大纲新增 → 保存 → 刷新仍在
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'l4-outline.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 700));
};

resetLogs(logs);
await goto(page, '/chapters/1794659231374/tools/outline', { wait: 8000 });
await page.getByText('大纲剧情', { exact: false }).first().click();
await page.waitForTimeout(1500);
const addButtons = page.locator('button').filter({ hasText: '新增' });
let addBtn = addButtons.first();
for (let i = 0; i < (await addButtons.count()); i++) {
  const box = await addButtons.nth(i).boundingBox().catch(() => null);
  if (box && box.width > 0) {
    addBtn = addButtons.nth(i);
    break;
  }
}
await addBtn.click();
await page.waitForTimeout(1500);
const modal = await page.evaluate(() => {
  const root = document.querySelector('.ant-modal-wrap:not([style*="display: none"]), .ant-drawer-open');
  return root ? { found: true, text: (root.innerText || '').slice(0, 500), inputs: [...root.querySelectorAll('input, textarea')].map((e) => e.getAttribute('placeholder')) } : { found: false };
});
rec('OUTLINE-modal', modal);
if (modal.found) {
  const root = page.locator('.ant-modal-wrap:not([style*="display: none"]), .ant-drawer-open').first();
  const inputs = root.locator('input:not([type="hidden"])');
  const areas = root.locator('textarea');
  await inputs.nth(0).fill('【E2E-验收】第一章：信号与铜牌');
  if (await areas.count()) await areas.first().fill('林舟在旧港遇见苏晚，发现潮汐信标十二年后再次启动。两人决定前往地下观测站。');
  resetLogs(logs);
  await root.locator('button').filter({ hasText: /保\s*存|确\s*定|创\s*建/ }).first().click();
  await page.waitForTimeout(3500);
  const toast = await page.evaluate(() => [...document.querySelectorAll('.ant-message-notice-content')].map((e) => e.innerText));
  rec('OUTLINE-save', { toast, api: logs.api, errors: summarize(logs) });
  await shot(page, 'L4-outline-after-save');
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(8000);
  const after = await page.evaluate(() => (document.body.innerText || '').slice(0, 1600));
  rec('OUTLINE-reload', { hasTitle: after.includes('信号与铜牌'), text: after });
  await shot(page, 'L4-outline-after-reload');
}
await browser.close();
