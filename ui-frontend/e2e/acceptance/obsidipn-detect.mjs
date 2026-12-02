import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';
const OUT = path.join(EVIDENCE, 'obsidian-detect.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
resetLogs(logs);
await goto(page, '/settings?tab=obsidian', { wait: 6000 });
const detect = page.getByText('自动检测本机 Obsidian', { exact: false }).first();
const found = await detect.count();
if (found) {
  await detect.click();
  await page.waitForTimeout(6000);
}
const state = await page.evaluate(() => ({
  messages: [...document.querySelectorAll('.ant-message-notice-content, .ant-notification-notice')].map((e) => (e.innerText || '').trim()).filter(Boolean),
  text: (document.body.innerText || '').slice(300, 1100),
}));
await shot(page, 'OBSIDIAN-detect');
const row = { id: 'OBSIDIAN-detect', found, ...state, api: logs.api.filter((a) => a.method !== 'GET'), errors: summarize(logs) };
fs.appendFileSync(OUT, JSON.stringify(row) + '\n', 'utf-8');
console.log(JSON.stringify(row).slice(0, 1200));
await browser.close();
