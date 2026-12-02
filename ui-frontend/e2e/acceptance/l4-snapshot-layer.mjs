// 章节快照/版本 + 弹窗与 AI 面板层级
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'l4-snapshot-layer.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 600));
};

resetLogs(logs);
await goto(page, '/chapters/1794659231374', { wait: 9000 });

// 快照
const snapBtn = page.getByText('章节快照', { exact: true }).first();
rec('SNAP-button', { count: await snapBtn.count() });
if (await snapBtn.count()) {
  await snapBtn.click();
  await page.waitForTimeout(2500);
  const st = await page.evaluate(() => {
    const root = document.querySelector('.ant-modal-wrap:not([style*="display: none"]), .ant-drawer-open');
    return { dialog: root ? (root.innerText || '').slice(0, 700) : null, textTail: (document.body.innerText || '').slice(-500) };
  });
  await shot(page, 'L4-snapshot');
  rec('SNAP-open', { ...st, api: logs.api, errors: summarize(logs) });
  // 若有确认按钮，创建快照
  const root = page.locator('.ant-modal-wrap:not([style*="display: none"]), .ant-drawer-open').first();
  if (await root.count()) {
    const btn = root.locator('button').filter({ hasText: /创\s*建|保\s*存|确\s*定|快\s*照/ }).first();
    if (await btn.count()) {
      resetLogs(logs);
      await btn.click();
      await page.waitForTimeout(3000);
      rec('SNAP-create', { api: logs.api, toast: await page.evaluate(() => [...document.querySelectorAll('.ant-message-notice-content')].map((e) => e.innerText)), errors: summarize(logs) });
      await shot(page, 'L4-snapshot-after');
    }
  }
  await page.keyboard.press('Escape');
} else {
  rec('SNAP-open', { found: false });
}

// 层级：打开 AI 面板 + 新建章节弹窗
await goto(page, '/chapters/1794659231374', { wait: 8000 });
await page.locator('button[aria-label="创作 AI 助手（点击展开/收起）"]').first().click();
await page.waitForTimeout(1500);
const newChapter = page.getByText('新建章节', { exact: true }).first();
if (await newChapter.count()) {
  await newChapter.click();
  await page.waitForTimeout(2000);
}
const z = await page.evaluate(() => {
  const zi = (el) => (el ? getComputedStyle(el).zIndex : null);
  const panel = document.querySelector('[data-testid="embedded-ai-panel"]');
  const modal = document.querySelector('.ant-modal-wrap:not([style*="display: none"])');
  const mask = document.querySelector('.ant-modal-mask');
  return { panel: zi(panel), modal: zi(modal), mask: zi(mask), panelBox: panel ? panel.getBoundingClientRect().toJSON() : null, dialogText: modal ? (modal.innerText || '').slice(0, 300) : null };
});
await shot(page, 'L4-layer-ai-modal');
rec('LAYER', z);
await browser.close();
