// 供应商假 Key：连接提供商 → 自定义模型 API / 第三方提供商，盘点表单
import { openApp, goto, shot, writeResult } from './probe-lib.mjs';

const { browser, page } = await openApp({ viewport: { width: 1600, height: 1000 } });
await goto(page, '/ai/models', { wait: 8000 });
await page.getByText('连接提供商 (货架)', { exact: false }).first().click();
await page.waitForTimeout(1500);
// 切到自定义模型 API
const custom = page.getByText('自定义模型 API', { exact: true }).first();
if (await custom.count()) {
  await custom.click();
  await page.waitForTimeout(1200);
}
const info = await page.evaluate(() => {
  const root = document.querySelector('.ant-modal-wrap:not([style*="display: none"])');
  return {
    text: (root?.innerText || '').slice(0, 2000),
    inputs: [...(root?.querySelectorAll('input, textarea') || [])].map((e) => ({ id: e.id, ph: e.getAttribute('placeholder'), type: e.type })),
    buttons: [...(root?.querySelectorAll('button') || [])].map((b) => ({ t: (b.innerText || '').trim(), disabled: b.disabled })).filter((b) => b.t),
  };
});
await shot(page, 'PROV-custom-modal');
writeResult('provider-custom-modal', info);
console.log(JSON.stringify(info, null, 2).slice(0, 5000));
await browser.close();
