// 全局 AI：发送消息、会话列表、失败提示
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, summarize, shot, EVIDENCE, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'l0-ai-send.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 600));
};

await goto(page, '/', { wait: 5000 });
await page.locator('button[aria-label="全局 AI 助手"]').first().click();
await page.waitForTimeout(1200);
const ta = page.locator('textarea[data-testid="global-input"]').first();
rec('AI-input', { count: await ta.count(), visible: await ta.isVisible().catch(() => false) });
resetLogs(logs);
await ta.click();
await ta.fill('实机验收：请用一句话回答“你现在可以正常工作吗？”');
await page.keyboard.press('Enter');
const t0 = Date.now();
let text = '';
let last = -1;
let stable = 0;
while (Date.now() - t0 < 90000) {
  await page.waitForTimeout(2000);
  text = await page.evaluate(() => (document.querySelector('.ai-panel')?.innerText || '').slice(-6000));
  if (text.length === last) stable += 1;
  else stable = 0;
  last = text.length;
  if (stable >= 3 && text.length > 60) break;
}
await shot(page, 'L0-ai-send-result');
const s = summarize(logs);
rec('AI-send', {
  waitedMs: Date.now() - t0,
  tail: text.slice(-1200),
  apiCalls: logs.api.filter((a) => a.method !== 'GET'),
  apiErrors: s.apiErrors,
  pageErrors: s.pageErrors,
  consoleErrors: s.consoleErrors.slice(0, 5),
});
// 会话列表
const sessions = await page.evaluate(() => {
  const panel = document.querySelector('.ai-panel');
  return panel ? (panel.innerText || '').slice(0, 600) : '';
});
rec('AI-panel-text', { sessions });
await browser.close();
