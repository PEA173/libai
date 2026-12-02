import { openApp, goto } from './probe-lib.mjs';
const { browser, page } = await openApp({ viewport: { width: 1600, height: 1000 } });
await goto(page, '/chapters/1794659231374/tools/outline', { wait: 8000 });
await page.getByText('人物角色', { exact: false }).first().click();
await page.waitForTimeout(2000);
const info = await page.evaluate(() => {
  const els = [...document.querySelectorAll('button')].filter((b) => (b.innerText || '').includes('新增'));
  return els.map((b) => {
    const r = b.getBoundingClientRect();
    return { text: b.innerText, x: r.x, y: r.y, w: r.width, h: r.height, display: getComputedStyle(b).display, cls: b.className, parentCls: b.parentElement?.className };
  });
});
console.log(JSON.stringify(info, null, 2));
const tabs = await page.evaluate(() => {
  return [...document.querySelectorAll('*')].filter((e) => e.children.length === 0 && (e.textContent || '').trim() === '人物角色').map((e) => {
    const r = e.getBoundingClientRect();
    return { x: r.x, y: r.y, w: r.width, h: r.height, cls: e.className, parentCls: e.parentElement?.className };
  });
});
console.log('TABS', JSON.stringify(tabs, null, 2));
await browser.close();
