// 假模型行：点「api」连通性按钮，捕获错误提示
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'provider-fake-key3.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 900));
};

resetLogs(logs);
await goto(page, '/ai/models', { wait: 8000 });
const row = page.getByText('E2E假Key测试 · e2e-fake-model', { exact: false }).first();
const count = await row.count();
rec('FAKE3-row', { count });
if (count) {
  const info = await page.evaluate(() => {
    const el = [...document.querySelectorAll('*')].find((e) => e.children.length === 0 && (e.textContent || '').includes('e2e-fake-model'));
    let n = el;
    for (let i = 0; i < 6 && n; i++) {
      if (n.querySelectorAll && n.querySelectorAll('button').length > 0) break;
      n = n.parentElement;
    }
    return n ? {
      cls: n.className,
      text: (n.innerText || '').slice(0, 300),
      buttons: [...n.querySelectorAll('button')].map((b) => ({ aria: b.getAttribute('aria-label'), title: b.getAttribute('title'), icon: b.querySelector('[aria-label]')?.getAttribute('aria-label') })),
    } : null;
  });
  rec('FAKE3-rowinfo', info);
  const apiBtn = page.locator('button:has([aria-label="api"])').last();
  const btnCount = await apiBtn.count();
  rec('FAKE3-apibtn', { btnCount });
  if (btnCount) {
    resetLogs(logs);
    await apiBtn.click();
    await page.waitForTimeout(12000);
    const state = await page.evaluate(() => ({
      messages: [...document.querySelectorAll('.ant-message-notice-content, .ant-notification-notice')].map((e) => (e.innerText || '').trim()).filter(Boolean),
      statusText: (document.body.innerText.match(/已连接|未连接|连接失败|测试中|检测中/g) || []).join(','),
    }));
    await shot(page, 'PROV-fake-connect-error');
    rec('FAKE3-test', { ...state, api: logs.api.filter((a) => a.method !== 'GET'), errors: summarize(logs) });
  }
}
await browser.close();
