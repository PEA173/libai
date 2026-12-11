// T-3 探针：打开部署版前端（后端 18765 直出 resources/frontend），列出可点的助手入口
import { chromium } from 'playwright';
import fs from 'node:fs';

const OUT = 'D:/梨最好食-恢复/梨最好食/梨最好食小说创作软件开发项目/梨最好食小说创作/docs/_t3_ui';
fs.mkdirSync(OUT, { recursive: true });

const browser = await chromium.launch({
  headless: false,
  channel: 'chrome',
  args: ['--window-size=1600,1000'],
});
const ctx = await browser.newContext({ viewport: { width: 1600, height: 950 }, locale: 'zh-CN' });
const page = await ctx.newPage();
const logs = [];
page.on('console', (m) => logs.push(`[${m.type()}] ${m.text()}`.slice(0, 300)));
page.on('pageerror', (e) => logs.push(`[pageerror] ${e.message}`.slice(0, 300)));

await page.goto('http://127.0.0.1:18765/', { waitUntil: 'domcontentloaded', timeout: 60000 });
await page.waitForTimeout(9000);
await page.screenshot({ path: `${OUT}/01-home.png`, fullPage: false });

const cands = await page.evaluate(() => {
  const out = [];
  const nodes = document.querySelectorAll('button, [role="button"], a, [data-testid]');
  nodes.forEach((el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) return;
    const t = (el.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 40);
    const label = el.getAttribute('aria-label') || '';
    const title = el.getAttribute('title') || '';
    const tid = el.getAttribute('data-testid') || '';
    if (!t && !label && !title && !tid) return;
    out.push({ tag: el.tagName, t, label, title, tid, x: Math.round(r.x), y: Math.round(r.y) });
  });
  return out.slice(0, 120);
});
fs.writeFileSync(`${OUT}/01-candidates.json`, JSON.stringify(cands, null, 2), 'utf8');
fs.writeFileSync(`${OUT}/console.log`, logs.join('\n'), 'utf8');
console.log('candidates:', cands.length);
cands.filter((c) => /AI|助手|梨白|对话|聊天/i.test(`${c.t}${c.label}${c.title}${c.tid}`))
  .forEach((c) => console.log(JSON.stringify(c)));
await browser.close();
