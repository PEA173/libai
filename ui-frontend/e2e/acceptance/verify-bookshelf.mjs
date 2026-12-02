// 复核：书架作品卡片在充分等待后是否显示真实章节/字数
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'flow-bookshelf-verify.json');
const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const samples = [];
for (const wait of [3000, 6000, 9000, 12000]) {
  if (wait === 3000) await goto(page, '/', { wait: 3000 });
  else await page.waitForTimeout(wait - samples[samples.length - 1].wait);
  const s = await page.evaluate(() => {
    const text = (document.body.innerText || '');
    const m = text.match(/(\d+)\s*部作品\s*·\s*(\d+)字\s*·\s*(\d+)\s*章节/);
    const card = [...document.querySelectorAll('[class*="novel-card"], [class*="book-card"], [class*="card"]')]
      .map((el) => (el.innerText || '').replace(/\s+/g, ' ').trim())
      .find((t) => t.includes('星海拾遗'));
    return { summary: m ? m[0] : null, card: card ? card.slice(0, 200) : null, sidebar: text.includes('0 章 · 0 字') ? '0章0字' : text.includes('3 章') ? '3章' : 'unknown' };
  });
  samples.push({ wait, ...s });
}
await shot(page, 'FLOW-bookshelf-verify-12s');
fs.writeFileSync(OUT, JSON.stringify({ samples, errors: summarize(logs) }, null, 2), 'utf-8');
console.log(JSON.stringify(samples, null, 2));
await browser.close();
