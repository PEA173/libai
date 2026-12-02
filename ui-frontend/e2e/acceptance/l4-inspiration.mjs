// L4：灵感暂存箱 新建 → 列表可见 → 刷新仍在
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'l4-inspiration.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 700));
};

resetLogs(logs);
await goto(page, '/inspirations', { wait: 7000 });
await page.getByText('收藏灵感', { exact: true }).first().click();
await page.waitForTimeout(1500);
const modal = await page.evaluate(() => {
  const root = document.querySelector('.ant-modal-wrap:not([style*="display: none"])');
  return root ? { found: true, text: (root.innerText || '').slice(0, 600), inputs: [...root.querySelectorAll('input, textarea')].map((e) => e.getAttribute('placeholder')) } : { found: false };
});
rec('INSP-modal', modal);
if (modal.found) {
  const root = page.locator('.ant-modal-wrap:not([style*="display: none"])').first();
  const inputs = root.locator('input');
  const areas = root.locator('textarea');
  await inputs.nth(0).fill('【E2E-验收】潮汐信标的回声');
  if (await areas.count()) await areas.nth(0).fill('验收测试：用于验证灵感创建、落库与刷新恢复。');
  if ((await areas.count()) > 1) await areas.nth(1).fill('林舟在旧港听见潮汐信标，苏晚手里攥着一枚生锈的铜牌。');
  resetLogs(logs);
  await root.locator('button').filter({ hasText: /保\s*存|创\s*建|收\s*藏/ }).first().click();
  await page.waitForTimeout(3500);
  const toast = await page.evaluate(() => [...document.querySelectorAll('.ant-message-notice-content')].map((e) => e.innerText));
  rec('INSP-save', { toast, api: logs.api, errors: summarize(logs) });
  await shot(page, 'L4-inspiration-after-save');
  // 刷新复核
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(7000);
  const after = await page.evaluate(() => (document.body.innerText || '').slice(0, 1600));
  rec('INSP-reload', { hasTitle: after.includes('潮汐信标的回声'), text: after });
  await shot(page, 'L4-inspiration-after-reload');
}
await browser.close();
