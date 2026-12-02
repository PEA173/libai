// MCP：添加 stdio 外部服务 → 保存 → 列表可见 → 删除
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'mcp-crud.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 700));
};
const NAME = 'e2e_mcp_test';

resetLogs(logs);
await goto(page, '/settings?tab=mcp', { wait: 6000 });
await page.getByText('添加外部服务', { exact: true }).first().click();
await page.waitForTimeout(1500);
const modal = await page.evaluate(() => {
  const root = document.querySelector('.ant-modal-wrap:not([style*="display: none"])');
  return root ? { found: true, text: (root.innerText || '').slice(0, 500), inputs: [...root.querySelectorAll('input, textarea')].map((e) => e.getAttribute('placeholder')) } : { found: false };
});
rec('MCP-modal', modal);
if (modal.found) {
  const root = page.locator('.ant-modal-wrap:not([style*="display: none"])').first();
  await root.locator('#name').fill(NAME);
  await root.locator('#command').fill('node');
  await root.locator('#args').fill('--version');
  await shot(page, 'MCP-add-modal');
  resetLogs(logs);
  const save = root.locator('button').filter({ hasText: /确认添加|保\s*存/ }).first();
  await save.click();
  await page.waitForTimeout(4000);
  const toast = await page.evaluate(() => [...document.querySelectorAll('.ant-message-notice-content')].map((e) => e.innerText));
  const list = await page.evaluate(() => (document.body.innerText || '').slice(400, 1800));
  await shot(page, 'MCP-after-save');
  rec('MCP-save', { toast, hasServer: list.includes(NAME), api: logs.api, errors: summarize(logs), list: list.slice(0, 600) });

  // 删除测试服务
  const card = page.locator('.ant-card').filter({ hasText: NAME }).first();
  if (await card.count()) {
    resetLogs(logs);
    const del = card.locator('button.ant-btn-dangerous').first();
    if (await del.count()) {
      await del.click();
      await page.waitForTimeout(800);
      const confirm = page.locator('.ant-popconfirm button, .ant-popover button').filter({ hasText: /确\s*定|确\s*认|删\s*除/ }).first();
      if (await confirm.count()) {
        await confirm.click();
        await page.waitForTimeout(3000);
      }
      const after = await page.evaluate(() => (document.body.innerText || '').slice(400, 1200));
      await shot(page, 'MCP-after-delete');
      rec('MCP-delete', { removed: !after.includes(NAME), api: logs.api, errors: summarize(logs) });
    } else {
      rec('MCP-delete', { error: '找不到删除按钮' });
    }
  } else {
    rec('MCP-delete', { error: '找不到服务卡片' });
  }
}
await browser.close();
