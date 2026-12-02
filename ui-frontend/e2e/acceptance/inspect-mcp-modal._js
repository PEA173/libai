import { openApp, goto } from './probe-lib.mjs';
const { browser, page } = await openApp({ viewport: { width: 1600, height: 1000 } });
await goto(page, '/settings?tab=mcp', { wait: 6000 });
await page.getByText('添加外部服务', { exact: true }).first().click();
await page.waitForTimeout(1500);
const info = await page.evaluate(() => {
  const root = document.querySelector('.ant-modal-wrap:not([style*="display: none"])');
  const fields = [...root.querySelectorAll('.ant-form-item')].map((item) => ({
    label: (item.querySelector('label')?.textContent || '').trim(),
    inputId: item.querySelector('input, textarea')?.id || '',
    name: item.querySelector('input, textarea')?.getAttribute('name') || '',
    placeholder: item.querySelector('input, textarea')?.getAttribute('placeholder') || '',
  }));
  const buttons = [...root.querySelectorAll('button')].map((b) => ({ text: (b.innerText || '').trim(), disabled: b.disabled, cls: b.className.slice(0, 40) }));
  return { fields, buttons };
});
console.log(JSON.stringify(info, null, 2).slice(0, 5000));
await browser.close();
