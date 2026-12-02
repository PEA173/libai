// 人物角色：新增 → 保存 → 刷新持久化
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'l2-world-character.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 700));
};

resetLogs(logs);
await goto(page, '/chapters/1794659231374/tools/outline', { wait: 8000 });
await page.getByText('人物角色', { exact: false }).first().click();
await page.waitForTimeout(1500);
const addButtons = page.locator('button').filter({ hasText: '新增' });
const addCount = await addButtons.count();
let addBtn = addButtons.first();
for (let i = 0; i < addCount; i++) {
  const box = await addButtons.nth(i).boundingBox().catch(() => null);
  if (box && box.width > 0) {
    addBtn = addButtons.nth(i);
    break;
  }
}
await addBtn.click();
await page.waitForTimeout(1800);
const modal = await page.evaluate(() => {
  const root = document.querySelector('.ant-modal-wrap:not([style*="display: none"]), .ant-drawer-open');
  if (!root) return { found: false };
  return {
    found: true,
    title: (root.querySelector('.ant-modal-title, .ant-drawer-title')?.textContent || '').trim(),
    inputs: [...root.querySelectorAll('input, textarea')].map((e, i) => ({ i, ph: e.getAttribute('placeholder'), tag: e.tagName })),
    buttons: [...root.querySelectorAll('button')].map((b) => (b.innerText || '').trim()).filter(Boolean),
    text: (root.innerText || '').slice(0, 800),
  };
});
await shot(page, 'L2-world-character-modal');
rec('CHAR-modal', modal);

if (modal.found) {
  const root = page.locator('.ant-modal-wrap:not([style*="display: none"]), .ant-drawer-open').first();
  const inputs = root.locator('input:not([type="hidden"])');
  const textareas = root.locator('textarea');
  if (await inputs.count()) await inputs.first().fill('苏晚');
  if (await textareas.count()) {
    await textareas.first().fill('验收测试配角：与林舟一起调查潮汐信标，性格冷静，擅长解读旧档案。');
  }
  // 依次尝试保存按钮
  let saved = false;
  const saveBtn = root.locator('button').filter({ hasText: /保\s*存/ }).first();
  if (await saveBtn.count()) {
    resetLogs(logs);
    await saveBtn.click();
    saved = true;
  }
  await page.waitForTimeout(4000);
  const toast = await page.evaluate(() => [...document.querySelectorAll('.ant-message-notice-content')].map((e) => (e.innerText || '').trim()));
  rec('CHAR-save', { saved, toast, api: logs.api, errors: summarize(logs) });
  await shot(page, 'L2-world-character-after-save');

  // 刷新后复核
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(8000);
  await page.getByText('人物角色', { exact: false }).first().click();
  await page.waitForTimeout(2000);
  const after = await page.evaluate(() => (document.body.innerText || '').slice(0, 1600));
  rec('CHAR-reload', { hasSuWan: after.includes('苏晚'), text: after });
}
await browser.close();
