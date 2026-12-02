// 实机：点“新建作品”后的真实去向与首屏
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, summarize, shot, EVIDENCE, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'flow-create-novel.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 700));
};

await goto(page, '/', { wait: 5000 });
resetLogs(logs);
await page.getByRole('button', { name: '新建作品' }).first().click();
await page.waitForTimeout(3500);
const state = await page.evaluate(() => ({
  url: location.pathname + location.search,
  text: (document.body.innerText || '').slice(0, 2500),
}));
await shot(page, 'FLOW-create-novel-entry');
rec('CREATE-entry', { ...state, api: logs.api.filter((a) => a.method !== 'GET'), errors: summarize(logs) });
await browser.close();
