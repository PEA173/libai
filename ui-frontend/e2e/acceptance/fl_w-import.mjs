// 实机：导入作品（真实上传 TXT）→ 书架可见
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'flow-import.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const TEST_TXT = path.resolve('..', 'docs', '全站实机验收-20261114', 'testdata', '[E2E-验收] 星海拾遗.txt');
const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 600));
};

await goto(page, '/', { wait: 5000 });
resetLogs(logs);
await page.getByRole('button', { name: /导入作品/ }).first().click();
await page.waitForTimeout(1200);
await shot(page, 'FLOW-import-modal');
const modalText = await page.evaluate(() => (document.querySelector('.ant-modal')?.innerText || '').slice(0, 500));
rec('IMPORT-modal', { modalText });

const fileInput = page.locator('.ant-modal input[type="file"]').first();
rec('IMPORT-input', { count: await fileInput.count() });
await fileInput.setInputFiles(TEST_TXT);
const t0 = Date.now();
let done = false;
let lastText = '';
while (Date.now() - t0 < 120000) {
  await page.waitForTimeout(1500);
  const text = await page.evaluate(() => (document.querySelector('.ant-modal')?.innerText || '') + '||' + (document.body.innerText || '').slice(0, 1200));
  lastText = text;
  if (/导入成功|已导入|创建成功/.test(text)) {
    done = true;
    break;
  }
  if (!(await page.locator('.ant-modal').count())) break;
}
await page.waitForTimeout(1500);
await shot(page, 'FLOW-import-after');
const s = summarize(logs);
rec('IMPORT-result', { done, waitedMs: Date.now() - t0, api: logs.api.filter((a) => a.method !== 'GET'), errors: s, body: lastText.slice(0, 1200) });

// 回到书架刷新，确认真实可见
resetLogs(logs);
await goto(page, '/', { wait: 5000 });
const listText = await page.evaluate(() => (document.body.innerText || '').slice(0, 1500));
await shot(page, 'FLOW-import-bookshelf');
rec('IMPORT-bookshelf', { listText, api: logs.api.filter((a) => a.method !== 'GET'), errors: summarize(logs) });
await browser.close();
