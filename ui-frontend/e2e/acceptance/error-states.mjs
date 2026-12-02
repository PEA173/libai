// 错误态：404 / 500 / 不存在作品 / 非法设置分区
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, writeResult, summarize, resetLogs } from './probe-lib.mjs';

const { browser, page, logs } = await openApp({ viewport: { width: 1280, height: 800 } });
const out = {};
for (const [id, route] of [
  ['404', '/404'],
  ['500', '/500'],
  ['unknown', '/definitely-not-a-route'],
  ['missing-novel', '/chapters/999999999'],
  ['bad-settings-tab', '/settings?tab=not-a-tab'],
]) {
  resetLogs(logs);
  await goto(page, route, { wait: 4000 });
  const st = await page.evaluate(() => ({
    url: location.pathname + location.search,
    text: (document.body.innerText || '').trim().slice(0, 1200),
  }));
  out[id] = { ...st, errors: summarize(logs) };
  console.log(id, st.url, st.text.slice(0, 200).replace(/\s+/g, ' '));
}
writeResult('error-states', out);
await browser.close();
