// 大纲设定总览：人物角色区块盘点
import { openApp, goto, shot, writeResult } from './probe-lib.mjs';

const { browser, page } = await openApp({ viewport: { width: 1600, height: 1000 } });
await goto(page, '/chapters/1794659231374/tools/outline', { wait: 8000 });
await page.getByText('人物角色', { exact: false }).first().click();
await page.waitForTimeout(2500);
const info = await page.evaluate(() => {
  const visible = (el) => el.getBoundingClientRect().width > 0;
  return {
    text: (document.body.innerText || '').slice(0, 2200),
    buttons: [...document.querySelectorAll('button')].filter(visible).map((b) => (b.innerText || b.getAttribute('aria-label') || '').trim()).filter(Boolean),
    inputs: [...document.querySelectorAll('input, textarea')].filter(visible).map((e) => ({ ph: e.getAttribute('placeholder'), val: (e.value || '').slice(0, 30) })),
  };
});
await shot(page, 'L2-outline-characters');
writeResult('l2-outline-characters', info);
console.log(JSON.stringify(info, null, 2).slice(0, 5000));
await browser.close();
