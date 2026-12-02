// 诊断：编辑器保存为什么没有 PUT
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'diag-editor-save.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 800));
};

await goto(page, '/chapters/1794659231374', { wait: 10000 });
const dom = await page.evaluate(() => {
  const pms = [...document.querySelectorAll('.ProseMirror')].map((el, i) => {
    const r = el.getBoundingClientRect();
    return { i, x: r.x, y: r.y, w: r.width, h: r.height, cls: el.className, editable: el.getAttribute('contenteditable'), textLen: (el.innerText || '').length };
  });
  const statusEls = [...document.querySelectorAll('*')]
    .filter((e) => e.children.length === 0 && /^(已保存|保存中|未保存|保存失败)$/.test((e.textContent || '').trim()))
    .map((e) => ({ text: e.textContent.trim(), cls: e.className, visible: e.getBoundingClientRect().width > 0 }));
  return { pms, statusEls };
});
rec('DIAG-dom', dom);

// 点可见的 ProseMirror
const idx = dom.pms.findIndex((p) => p.w > 300 && p.h > 100);
const pm = page.locator('.ProseMirror').nth(idx >= 0 ? idx : 0);
await pm.click();
await page.keyboard.press('Control+End');
await page.keyboard.type('\n【诊断】手动保存测试', { delay: 10 });
await page.waitForTimeout(1200);
const afterType = await page.evaluate(() => ({
  status: [...document.querySelectorAll('*')].filter((e) => e.children.length === 0 && /^(已保存|保存中|未保存|保存失败)$/.test((e.textContent || '').trim())).map((e) => e.textContent.trim()),
  textLen: document.querySelectorAll('.ProseMirror')[0]?.innerText?.length || 0,
}));
rec('DIAG-after-type', afterType);

// Ctrl+S 强制保存
resetLogs(logs);
await page.keyboard.press('Control+s');
await page.waitForTimeout(6000);
const messages = await page.evaluate(() => [...document.querySelectorAll('.ant-message-notice-content, .ant-notification-notice')].map((e) => (e.innerText || '').trim()));
rec('DIAG-ctrlS', { api: logs.api, messages, errors: summarize(logs) });

// 不再直接 PUT 覆盖正文：只做读取对照，避免破坏验收数据
const getOne = await page.evaluate(async () => {
  const r = await fetch('/api/novel/1794659231374/chapters/1794659244932');
  return { status: r.status };
});
rec('DIAG-direct-api', getOne);
await shot(page, 'DIAG-editor-save');
await browser.close();
