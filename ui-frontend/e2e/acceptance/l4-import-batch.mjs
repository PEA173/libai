// L4：批量导入 200 章 → 章节数/耗时/是否卡死
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'l4-import-batch.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const TXT = path.resolve('..', 'docs', '全站实机验收-20261114', 'testdata', '[E2E-验收] 批量二百章.txt');
// 生成 200 章测试文件（UTF-8）
const lines = ['[E2E-验收] 批量二百章', '作者：验收测试', '简介：用于验证批量导入的章节切分与性能。', ''];
for (let i = 1; i <= 200; i++) {
  lines.push(`第${i}章 批量章节${i}`);
  lines.push('');
  lines.push(`这是批量导入验收的第 ${i} 章正文。林舟与苏晚沿着潮汐信标留下的坐标继续调查，第 ${i} 次记录显示信标仍在重复同一段脉冲。字数用于验证切分与统计是否准确。`);
  lines.push('');
}
fs.writeFileSync(TXT, lines.join('\n'), 'utf-8');

const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 600));
};

await goto(page, '/', { wait: 6000 });
await page.getByRole('button', { name: /导入作品/ }).first().click();
await page.waitForTimeout(1000);
resetLogs(logs);
const t0 = Date.now();
await page.locator('.ant-modal input[type="file"]').first().setInputFiles(TXT);
let done = false;
let text = '';
while (Date.now() - t0 < 240000) {
  await page.waitForTimeout(2000);
  text = await page.evaluate(() => (document.querySelector('.ant-modal')?.innerText || '') + '||' + (document.body.innerText || '').slice(0, 800));
  if (/导入成功|已导入|创建成功/.test(text)) {
    done = true;
    break;
  }
}
const elapsed = Date.now() - t0;
await shot(page, 'L4-import-batch-after');
rec('BATCH-import', { done, elapsedMs: elapsed, api: logs.api.filter((a) => a.method !== 'GET').slice(-10), errors: summarize(logs) });

// 服务端核对
const check = await page.evaluate(async () => {
  const r = await fetch('/api/novel/list');
  const j = await r.json();
  const list = j?.data?.novels || [];
  const target = list.find((n) => (n.title || '').includes('批量二百章'));
  if (!target) return { found: false, titles: list.map((n) => n.title) };
  const c = await (await fetch(`/api/novel/${target.id}/chapters`)).json();
  const chapters = c?.data?.chapters || [];
  return { found: true, id: target.id, wordCount: target.word_count, chapterCount: target.chapter_count, apiChapters: chapters.length, first: chapters[0]?.title, last: chapters[chapters.length - 1]?.title };
});
rec('BATCH-verify', check);
await browser.close();
