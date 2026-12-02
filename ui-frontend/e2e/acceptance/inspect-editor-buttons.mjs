import { openApp, goto } from './probe-lib.mjs';
const { browser, page } = await openApp({ viewport: { width: 1600, height: 1000 } });
await goto(page, '/chapters/1794659231374', { wait: 9000 });
const info = await page.evaluate(() => {
  const btns = [...document.querySelectorAll('button')].map((b) => ({
    label: b.getAttribute('aria-label') || '',
    title: b.getAttribute('title') || '',
    text: (b.innerText || '').trim().slice(0, 30),
    cls: b.className.slice(0, 80),
    visible: b.getBoundingClientRect().width > 0,
  }));
  return {
    aiButtons: btns.filter((b) => /AI|助手|机器人|robot/i.test(b.label + b.title + b.text + b.cls)),
    allVisible: btns.filter((b) => b.visible).map((b) => b.label || b.text).filter(Boolean).slice(0, 80),
  };
});
console.log(JSON.stringify(info, null, 2).slice(0, 6000));
await browser.close();
