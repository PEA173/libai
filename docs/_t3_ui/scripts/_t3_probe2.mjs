// T-3 步骤2：打开 AI 助手面板，抓输入区与步骤区结构
import { chromium } from 'playwright';
import fs from 'node:fs';

const OUT = 'D:/梨最好食-恢复/梨最好食/梨最好食小说创作软件开发项目/梨最好食小说创作/docs/_t3_ui';
fs.mkdirSync(OUT, { recursive: true });

const browser = await chromium.launch({ headless: false, channel: 'chrome', args: ['--window-size=1600,1000'] });
const ctx = await browser.newContext({ viewport: { width: 1600, height: 950 }, locale: 'zh-CN' });
const page = await ctx.newPage();
const logs = [];
page.on('console', (m) => logs.push(`[${m.type()}] ${m.text()}`.slice(0, 300)));
page.on('pageerror', (e) => logs.push(`[pageerror] ${e.message}`.slice(0, 300)));

await page.goto('http://127.0.0.1:18765/', { waitUntil: 'domcontentloaded', timeout: 60000 });
await page.waitForTimeout(8000);
await page.locator('button[aria-label="AI 助手"]').first().click();
await page.waitForTimeout(3500);
await page.screenshot({ path: `${OUT}/02-panel.png` });

const info = await page.evaluate(() => {
  const ta = [...document.querySelectorAll('textarea, [contenteditable="true"]')].map((el) => {
    const r = el.getBoundingClientRect();
    return { tag: el.tagName, ph: el.getAttribute('placeholder') || '', tid: el.getAttribute('data-testid') || '', x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) };
  });
  const steps = [...document.querySelectorAll('[data-testid="ai-message-steps"], [data-testid="assistant-steps"]')].map((el) => ({ tid: el.getAttribute('data-testid'), mode: el.getAttribute('data-mode'), n: el.getAttribute('data-step-count') }));
  return { ta, steps };
});
fs.writeFileSync(`${OUT}/02-info.json`, JSON.stringify(info, null, 2), 'utf8');
fs.writeFileSync(`${OUT}/console.log`, logs.join('\n'), 'utf8');
console.log(JSON.stringify(info, null, 2));
await browser.close();
