// 首屏快照：加载首页，输出可见文本、控制台错误、失败请求，并截图
import { openApp, goto, visibleText, summarize, shot, writeResult } from './probe-lib.mjs';

const { browser, page, logs } = await openApp();
const t0 = Date.now();
await goto(page, '/', { wait: 8000 });
const text = await visibleText(page);
const health = summarize(logs);
await shot(page, 'L0-home-1280');
const result = {
  url: page.url(),
  title: await page.title(),
  loadMs: Date.now() - t0,
  bodyTextHead: text.slice(0, 4000),
  ...health,
};
writeResult('snapshot-home', result);
console.log(JSON.stringify(result, null, 2));
await browser.close();
