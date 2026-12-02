import fs from 'node:fs';
import { openApp, goto, writeResult } from './probe-lib.mjs';
const { browser, page } = await openApp({ viewport: { width: 1600, height: 1000 } });
await goto(page, '/settings?tab=mcp', { wait: 6000 });
await page.getByText('添加外部服务', { exact: true }).first().click();
await page.waitForTimeout(1200);
const root = page.locator('.ant-modal-wrap:not([style*="display: none"])').first();
await root.locator('#name').fill('e2e_mcp_test');
await root.locator('#command').fill('node');
await root.locator('#args').fill('--version');
// 显式选择 STDIO
await root.locator('#transport_type').click().catch(() => {});
await page.waitForTimeout(600);
const opt = page.locator('.ant-select-item-option').filter({ hasText: /STDIO/i }).first();
if (await opt.count()) await opt.click();
await page.waitForTimeout(600);
const before = await page.evaluate(() => {
  const r = document.querySelector('.ant-modal-wrap:not([style*="display: none"])');
  return {
    values: ['name', 'transport_type', 'command', 'args'].map((id) => ({ id, v: document.getElementById(id)?.value || '' })),
    text: (r?.innerText || '').slice(0, 900),
  };
});
const btn = root.locator('button').filter({ hasText: /确认添加/ }).first();
await btn.click();
await page.waitForTimeout(3500);
const after = await page.evaluate(() => {
  const r = document.querySelector('.ant-modal-wrap:not([style*="display: none"])');
  return {
    modalOpen: !!r,
    errors: [...document.querySelectorAll('.ant-form-item-explain-error')].map((e) => e.textContent),
    toasts: [...document.querySelectorAll('.ant-message-notice-content')].map((e) => e.innerText),
    text: (r?.innerText || '').slice(0, 900),
  };
});
writeResult('diag-mcp-save', { before, after });
console.log(JSON.stringify({ before, after }, null, 2).slice(0, 4000));
await browser.close();
