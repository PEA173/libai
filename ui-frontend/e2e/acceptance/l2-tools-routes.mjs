// 创作工具路由：tools 缺省 / graph / outline / analysis / bridge id
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'l2-tools-routes.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 500));
};
const routes = [
  '/chapters/1794659231374/tools',
  '/chapters/1794659231374/tools/graph',
  '/chapters/1794659231374/tools/outline',
  '/chapters/1794659231374/tools/analysis',
  '/chapters/bridge-1794659231374/tools/outline',
  '/chapters/bridge-1794659231374/tools/analysis',
];
for (const r of routes) {
  resetLogs(logs);
  await goto(page, r, { wait: 7000 });
  const st = await page.evaluate(() => ({
    url: location.pathname + location.search,
    text: (document.body.innerText || '').trim().slice(0, 1200),
    h: document.querySelectorAll('h1,h2,h3').length,
  }));
  const shotName = 'L2-tools-' + r.replace(/[^\w]/g, '_');
  await shot(page, shotName);
  rec(r, { ...st, errors: summarize(logs) });
}
await browser.close();
