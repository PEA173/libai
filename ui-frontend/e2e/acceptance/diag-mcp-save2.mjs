import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, writeResult } from './probe-lib.mjs';

const { browser, page } = await openApp({ viewport: { width: 1600, height: 1000 } });
const events = [];
page.on('console', (m) => { if (m.type() === 'error' || m.type() === 'warning') events.push({ type: m.type(), text: m.text().slice(0, 300) }); });
page.on('pageerror', (e) => events.push({ type: 'pageerror', text: String(e).slice(0, 300) }));
page.on('request', (r) => { if (r.url().includes('/api/mcp')) events.push({ type: 'request', url: r.url(), method: r.method(), body: (r.postData() || '').slice(0, 400) }); });
page.on('response', (r) => { if (r.url().includes('/api/mcp')) events.push({ type: 'response', url: r.url(), status: r.status() }); });

await goto(page, '/settings?tab=mcp', { wait: 6000 });
await page.getByText('添加外部服务', { exact: true }).first().click();
await page.waitForTimeout(1200);
const root = page.locator('.ant-modal-wrap:not([style*="display: none"])').first();
// 用官方预设填入
const preset = root.locator('button').filter({ hasText: 'SQLite 本地小说数据库' }).first();
const presetCount = await preset.count();
if (presetCount) {
  await preset.click();
  await page.waitForTimeout(1000);
}
const values = await page.evaluate(() => ({
  name: document.getElementById('name')?.value,
  transport: document.getElementById('transport_type')?.value,
  command: document.getElementById('command')?.value,
  args: document.getElementById('args')?.value,
  selectText: [...document.querySelectorAll('.ant-select-selection-item')].map((e) => e.textContent).join('|'),
}));
const save = root.locator('button').filter({ hasText: /确认添加/ }).first();
await save.click();
await page.waitForTimeout(4000);
const after = await page.evaluate(() => ({
  modalOpen: !!document.querySelector('.ant-modal-wrap:not([style*="display: none"])'),
  errors: [...document.querySelectorAll('.ant-form-item-explain-error')].map((e) => e.textContent),
  toasts: [...document.querySelectorAll('.ant-message-notice-content')].map((e) => e.innerText),
}));
// 后端 API 直连对照
const api = await page.evaluate(async () => {
  const r = await fetch('/api/mcp/servers', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ name: 'e2e_mcp_api_test', transport_type: 'stdio', command: 'node', args: ['--version'] }),
  });
  return { status: r.status, body: (await r.text()).slice(0, 500) };
});
await shot(page, 'DIAG-mcp-save');
const out = { presetCount, values, after, events, api };
writeResult('diag-mcp-save2', out);
console.log(JSON.stringify(out, null, 2).slice(0, 6000));
await browser.close();
