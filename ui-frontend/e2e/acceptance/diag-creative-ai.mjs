// 创作 AI 面板：发送后是否消失 / 是否给出回答
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'diag-creative-ai.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 700));
};
const panelState = () =>
  page.evaluate(() => {
    const el = document.querySelector('[data-testid="embedded-ai-panel"]');
    if (!el) return { present: false };
    const r = el.getBoundingClientRect();
    const text = (el.innerText || '').trim();
    return { present: true, x: r.x, w: r.width, h: r.height, textLen: text.length, tail: text.slice(-500) };
  });

await goto(page, '/chapters/1794659231374', { wait: 10000 });
await page.locator('button[aria-label="创作 AI 助手（点击展开/收起）"]').first().click();
await page.waitForTimeout(2000);
rec('DCAI-open', await panelState());
const input = page.locator('[data-testid="embedded-ai-panel"] textarea').first();
await input.click();
await input.fill('本章主角叫什么？只回答名字。');
resetLogs(logs);
await page.keyboard.press('Enter');
const t0 = Date.now();
for (const at of [2000, 5000, 10000, 20000, 35000, 60000]) {
  await page.waitForTimeout(Math.max(0, at - (Date.now() - t0)));
  const st = await panelState();
  rec(`DCAI-t${at}`, { ...st, apiCount: logs.api.length, lastApi: logs.api.slice(-2) });
  if (at === 10000) await shot(page, 'DCAI-10s');
  if (at === 60000) await shot(page, 'DCAI-60s');
  if (st.present && /林舟/.test(st.tail || '')) {
    rec('DCAI-answer', { at, tail: st.tail });
    break;
  }
}
rec('DCAI-final', { api: logs.api.filter((a) => a.method !== 'GET').slice(-10), errors: summarize(logs) });
await browser.close();
