import { openApp, goto, shot, writeResult } from './probe-lib.mjs';
const { browser, page } = await openApp({ viewport: { width: 1600, height: 1000 } });
await goto(page, '/ai/models', { wait: 8000 });
await page.getByText('连接提供商 (货架)', { exact: false }).first().click();
await page.waitForTimeout(2000);
const info = await page.evaluate(() => {
  const root = document.querySelector('.ant-modal-wrap:not([style*="display: none"]), .ant-drawer-open');
  return {
    found: !!root,
    text: (root?.innerText || '').slice(0, 2500),
    inputs: [...(root?.querySelectorAll('input, textarea') || [])].map((e) => ({ ph: e.getAttribute('placeholder'), id: e.id, type: e.type })),
    buttons: [...(root?.querySelectorAll('button') || [])].map((b) => (b.innerText || '').trim()).filter(Boolean).slice(0, 40),
  };
});
await shot(page, 'PROVIDER-shelf');
writeResult('provider-shelf', info);
console.log(JSON.stringify(info, null, 2).slice(0, 6000));
await browser.close();
