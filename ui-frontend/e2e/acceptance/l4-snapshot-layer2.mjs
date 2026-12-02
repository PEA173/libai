// 重试：章节快照（aria-label）与新建章节弹窗层级
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'l4-snapshot-layer2.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 600));
};

await goto(page, '/chapters/1794659231374', { wait: 9000 });
const snap = page.locator('button[aria-label="章节快照"], button:has-text("章节快照")').first();
rec('SNAP2-button', { count: await snap.count() });
if (await snap.count()) {
  resetLogs(logs);
  await snap.click();
  await page.waitForTimeout(2500);
  const st = await page.evaluate(() => {
    const root = document.querySelector('.ant-modal-wrap:not([style*="display: none"]), .ant-drawer-open');
    return { dialog: root ? (root.innerText || '').slice(0, 900) : null, bodyTail: (document.body.innerText || '').slice(-700) };
  });
  await shot(page, 'L4-snapshot2');
  rec('SNAP2-open', { ...st, api: logs.api, errors: summarize(logs) });
  const root = page.locator('.ant-modal-wrap:not([style*="display: none"]), .ant-drawer-open').first();
  if (await root.count()) {
    const btn = root.locator('button').filter({ hasText: /创\s*建|保\s*存|确\s*定|快\s*照/ }).first();
    if (await btn.count()) {
      resetLogs(logs);
      await btn.click();
      await page.waitForTimeout(3000);
      rec('SNAP2-create', { api: logs.api, toast: await page.evaluate(() => [...document.querySelectorAll('.ant-message-notice-content')].map((e) => e.innerText)) });
      await shot(page, 'L4-snapshot2-after');
    }
  }
  await page.keyboard.press('Escape');
}

// 新建章节：aria-label / 文本
let newBtn = page.locator('button:has-text("新建章节")').first();
rec('NEWCH-button', { count: await newBtn.count() });
if (await newBtn.count()) {
  await newBtn.click();
  await page.waitForTimeout(2000);
}
const z = await page.evaluate(() => {
  const zi = (el) => (el ? getComputedStyle(el).zIndex : null);
  const modal = document.querySelector('.ant-modal-wrap:not([style*="display: none"])');
  const mask = document.querySelector('.ant-modal-mask');
  return { modal: zi(modal), mask: zi(mask), dialogText: modal ? (modal.innerText || '').slice(0, 300) : null, path: location.pathname };
});
await shot(page, 'L4-layer2');
rec('LAYER2', z);
await browser.close();
