// 复核编辑器保存：等待 5s 自动保存间隔后再判持久化
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'flow-editor2.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const NOVEL_ID = '1794659231374';
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 700));
};
const editorText = () => page.evaluate(() => (document.querySelector('.ProseMirror')?.innerText || '').trim());

resetLogs(logs);
await goto(page, `/chapters/${NOVEL_ID}`, { wait: 10000 });
let content = await editorText();
if (!content) {
  const first = page.getByText('第一章 信号', { exact: false }).first();
  if (await first.count()) {
    await first.click();
    await page.waitForTimeout(3000);
    content = await editorText();
  }
}
rec('EDITOR2-open', { length: content.length, errors: summarize(logs).apiErrors });

const marker = `【E2E-验收】保存复核 ${Date.now()}`;
const pm = page.locator('.ProseMirror').first();
await pm.click();
await page.keyboard.press('Control+End');
await page.keyboard.type('\n' + marker, { delay: 5 });
await page.waitForTimeout(9000);
const saveCalls = logs.api.filter((a) => a.method !== 'GET');
const statusText = await page.evaluate(() => (document.body.innerText.match(/保存中|已保存|未保存|保存失败/g) || []).join(','));
rec('EDITOR2-save', { marker, saveCalls, statusText, errors: summarize(logs).apiErrors });
await shot(page, 'FLOW-editor2-after-autosave');

await page.reload({ waitUntil: 'domcontentloaded' });
await page.waitForTimeout(12000);
const afterReload = await editorText();
if (!afterReload) {
  const first = page.getByText('第一章 信号', { exact: false }).first();
  if (await first.count()) {
    await first.click();
    await page.waitForTimeout(3000);
  }
}
const finalText = await editorText();
rec('EDITOR2-reload', { length: finalText.length, markerPersisted: finalText.includes('保存复核'), tail: finalText.slice(-200) });
await shot(page, 'FLOW-editor2-after-reload');

// 版本记录按钮（快照/版本）
const verBtn = page.getByText('版本记录', { exact: false }).first();
const snapshotBtn = page.getByText('快照', { exact: true }).first();
rec('EDITOR2-version-buttons', { versionCount: await verBtn.count(), snapshotCount: await snapshotBtn.count() });
if (await verBtn.count()) {
  await verBtn.click();
  await page.waitForTimeout(2500);
  await shot(page, 'FLOW-editor2-versions');
  rec('EDITOR2-versions-text', { text: (await page.evaluate(() => (document.body.innerText || '').slice(-1500))) });
}
await browser.close();
