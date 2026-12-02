// 全局 AI：等待完整回复（最长 180s），判断是否真能回答
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, summarize, shot, EVIDENCE, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'l0-ai-wait.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const rec = (id, data) => fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');

await goto(page, '/', { wait: 5000 });
await page.locator('button[aria-label="全局 AI 助手"]').first().click();
await page.waitForTimeout(1000);
const ta = page.locator('textarea[data-testid="global-input"]').first();
await ta.click();
await ta.fill('实机验收：请只回答一句“可以正常工作”，不要解释。');
resetLogs(logs);
await page.keyboard.press('Enter');
const t0 = Date.now();
let last = '';
let unchanged = 0;
let finalText = '';
while (Date.now() - t0 < 180000) {
  await page.waitForTimeout(3000);
  finalText = await page.evaluate(() => (document.querySelector('.ai-panel')?.innerText || '').slice(-6000));
  if (finalText === last) unchanged += 1;
  else unchanged = 0;
  last = finalText;
  const done = !/正在回复|正在思考|已用时/.test(finalText) && /可以正常工作/.test(finalText);
  if (done || unchanged >= 6) break;
}
await shot(page, 'L0-ai-wait-final');
const s = summarize(logs);
rec('AI-wait', {
  waitedMs: Date.now() - t0,
  hasAnswer: /可以正常工作/.test(finalText),
  stillStreaming: /正在回复|正在思考/.test(finalText),
  tail: finalText.slice(-1500),
  apiCalls: logs.api.filter((a) => a.method !== 'GET'),
  apiErrors: s.apiErrors,
  pageErrors: s.pageErrors,
  failedRequests: s.failedRequests,
});
console.log(JSON.stringify({ waitedMs: Date.now() - t0, hasAnswer: /可以正常工作/.test(finalText), stillStreaming: /正在回复|正在思考/.test(finalText), apiErrors: s.apiErrors }, null, 2));
await browser.close();
