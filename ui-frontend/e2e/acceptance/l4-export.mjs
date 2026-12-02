// L4：编辑器导出（本章 TXT / Markdown / 全书 TXT）
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'l4-export.jsonl');
const DL = path.join(EVIDENCE, 'downloads');
fs.mkdirSync(DL, { recursive: true });
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 600));
};

await goto(page, '/chapters/1794659231374', { wait: 9000 });
resetLogs(logs);
// 打开“格式与导出”菜单
await page.getByText('格式与导出', { exact: true }).first().click();
await page.waitForTimeout(1200);
await shot(page, 'L4-export-menu');
const menu = await page.evaluate(() => [...document.querySelectorAll('.ant-dropdown, [role="menu"], .ant-popover')].map((e) => (e.innerText || '').trim()).filter(Boolean));
rec('EXPORT-menu', { menu, errors: summarize(logs).apiErrors });

const targets = [
  ['导出本章 TXT', 'chapter.txt'],
  ['导出本章 Markdown', 'chapter.md'],
  ['导出全书 TXT', 'book.txt'],
];
for (const [label, fname] of targets) {
  const item = page.getByText(label, { exact: false }).first();
  if (!(await item.count())) {
    rec(`EXPORT-${label}`, { ok: false, reason: '菜单项不存在' });
    continue;
  }
  try {
    const dlPromise = page.waitForEvent('download', { timeout: 30000 });
    await item.click();
    const dl = await dlPromise;
    const dest = path.join(DL, fname);
    await dl.saveAs(dest);
    const size = fs.statSync(dest).size;
    const buf = fs.readFileSync(dest);
    const head = buf.slice(0, 600).toString('utf-8');
    rec(`EXPORT-${label}`, { ok: size > 0, size, suggested: dl.suggestedFilename(), head: head.slice(0, 300), containsChapter: buf.includes(Buffer.from('第一章')) || buf.includes(Buffer.from('信号')) });
  } catch (e) {
    rec(`EXPORT-${label}`, { ok: false, error: String(e).slice(0, 300), apiErrors: summarize(logs).apiErrors });
    await shot(page, `L4-export-fail-${fname}`);
  }
  // 菜单可能关闭，重新打开
  await page.keyboard.press('Escape');
  await page.waitForTimeout(600);
  await page.getByText('格式与导出', { exact: true }).first().click().catch(() => {});
  await page.waitForTimeout(800);
}
await browser.close();
