import { openApp, goto, writeResult } from './probe-lib.mjs';
const { browser, page } = await openApp({ viewport: { width: 1600, height: 1000 } });
await goto(page, '/ai/models', { wait: 8000 });
const row = page.getByText('E2E假Key测试 · e2e-fake-model', { exact: false }).first();
const rowEl = row.locator('xpath=ancestor::*[.//button][1]');
const btns = rowEl.locator('button');
const n = await btns.count();
const out = [];
for (let i = 0; i < n; i++) {
  const b = btns.nth(i);
  await b.hover().catch(() => {});
  await page.waitForTimeout(600);
  const tip = await page.evaluate(() => {
    const t = [...document.querySelectorAll('.ant-tooltip:not(.ant-tooltip-hidden) .ant-tooltip-inner')].map((e) => (e.textContent || '').trim()).filter(Boolean);
    return t[t.length - 1] || '';
  });
  out.push({ i, aria: await b.getAttribute('aria-label'), tip });
}
writeResult('provider-icons-hover', out);
console.log(JSON.stringify(out, null, 2));
await browser.close();
