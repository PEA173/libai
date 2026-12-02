// 抓取人物新增的请求体与 422 响应体
import { openApp, goto, shot, writeResult } from './probe-lib.mjs';

const { browser, page } = await openApp({ viewport: { width: 1600, height: 1000 } });
const captured = [];
page.on('request', (r) => {
  if (r.url().includes('/api/creative/characters')) {
    captured.push({ kind: 'request', url: r.url(), method: r.method(), body: (r.postData() || '').slice(0, 1000) });
  }
});
page.on('response', async (r) => {
  if (r.url().includes('/api/creative/characters')) {
    let body = '';
    try {
      body = (await r.text()).slice(0, 1000);
    } catch {}
    captured.push({ kind: 'response', url: r.url(), status: r.status(), body });
  }
});

await goto(page, '/chapters/1794659231374/tools/outline', { wait: 8000 });
await page.getByText('人物角色', { exact: false }).first().click();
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
const root = page.locator('.ant-modal-wrap:not([style*="display: none"]), .ant-drawer-open').first();
const inputs = root.locator('input:not([type="hidden"])');
const textareas = root.locator('textarea');
await inputs.nth(0).fill('苏晚');
await inputs.nth(1).fill('配角');
await textareas.first().fill('验收测试配角：与林舟一起调查潮汐信标。');
const saveBtn = root.locator('button').filter({ hasText: /保\s*存/ }).first();
await saveBtn.click();
await page.waitForTimeout(4000);
const ui = await page.evaluate(() => ({
  toasts: [...document.querySelectorAll('.ant-message-notice-content')].map((e) => e.innerText),
  modalOpen: !!document.querySelector('.ant-modal-wrap:not([style*="display: none"])'),
}));
await shot(page, 'DIAG-character-save-422');
writeResult('diag-character-422', { captured, ui });
console.log(JSON.stringify({ captured, ui }, null, 2).slice(0, 5000));
await browser.close();
