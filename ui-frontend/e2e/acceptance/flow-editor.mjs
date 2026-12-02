// 实机：章节编辑器打开 → 编辑 → 自动保存 → 刷新持久化 → 版本记录
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'flow-editor.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const NOVEL_ID = process.env.ACCEPT_NOVEL_ID || '1794659231374';
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 700));
};
const editorText = () => page.evaluate(() => (document.querySelector('.ProseMirror')?.innerText || '').trim());

resetLogs(logs);
await goto(page, `/chapters/${NOVEL_ID}`, { wait: 9000 });
await shot(page, 'FLOW-editor-open');
const openState = await page.evaluate(() => ({
  url: location.pathname + location.search,
  title: document.title,
  text: (document.body.innerText || '').slice(0, 1400),
  editorCount: document.querySelectorAll('.ProseMirror').length,
  chapterRows: [...document.querySelectorAll('[class*="chapter"]')].map((e) => (e.innerText || '').trim()).filter((t) => t && t.length < 60).slice(0, 20),
}));
rec('EDITOR-open', { ...openState, errors: summarize(logs) });

// 若正文为空，点第一章
let content = await editorText();
if (!content) {
  const first = page.getByText('第一章 信号', { exact: false }).first();
  if (await first.count()) {
    await first.click();
    await page.waitForTimeout(3000);
  }
  content = await editorText();
}
rec('EDITOR-content', { length: content.length, head: content.slice(0, 200) });

// 编辑：在正文末尾追加验收标记
const marker = `\n【E2E-验收】编辑标记 ${Date.now()}`;
if (content) {
  resetLogs(logs);
  const pm = page.locator('.ProseMirror').first();
  await pm.click();
  await page.keyboard.press('Control+End');
  await page.keyboard.type(marker, { delay: 5 });
  await page.waitForTimeout(4000);
  const saveCalls = logs.api.filter((a) => a.method !== 'GET');
  const afterType = await editorText();
  rec('EDITOR-edit', { markerAdded: afterType.includes('编辑标记'), saveCalls, errors: summarize(logs).apiErrors });
  await shot(page, 'FLOW-editor-after-edit');

  // 刷新验证持久化
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(7000);
  const afterReload = await editorText();
  rec('EDITOR-reload', { length: afterReload.length, markerPersisted: afterReload.includes('编辑标记'), head: afterReload.slice(-200) });

  // 版本记录
  const verBtn = page.getByText('版本记录', { exact: false }).first();
  if (await verBtn.count()) {
    await verBtn.click();
    await page.waitForTimeout(2500);
    await shot(page, 'FLOW-editor-versions');
    const verText = await page.evaluate(() => (document.body.innerText || '').slice(-1800));
    rec('EDITOR-versions', { found: true, text: verText });
  } else {
    rec('EDITOR-versions', { found: false });
  }
} else {
  rec('EDITOR-edit', { error: '正文为空，无法编辑' });
}
await browser.close();
