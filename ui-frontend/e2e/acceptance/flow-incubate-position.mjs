// 孵化定位：选频道/分类后，逐阶段盘点表单控件
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'flow-incubate-position.json');
const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
await goto(page, '/incubate', { wait: 6000 });
const pid = (page.url().match(/incubate\/([^/]+)\/workspace/) || [])[1];
console.log('pid', pid);

// 选频道
const male = page.getByText('男频', { exact: true }).first();
if (await male.count()) {
  await male.click();
  await page.waitForTimeout(1500);
}
await shot(page, 'FLOW-position-after-channel');
const afterChannel = await page.evaluate(() => (document.body.innerText || '').slice(0, 1200));
console.log('AFTER_CHANNEL', afterChannel);

// 列出可见的分类候选（按钮/标签）
const cats = await page.evaluate(() => {
  const texts = [...document.querySelectorAll('button, [role="radio"], .ant-tag, label, [class*="chip"]')]
    .filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    })
    .map((el) => (el.innerText || '').trim())
    .filter((t) => t && t.length < 12);
  return [...new Set(texts)].slice(0, 80);
});
console.log('CANDIDATES', JSON.stringify(cats));

// 选择分类：优先都市，否则第一个看起来像分类的
const wanted = ['都市', '都市高武', '悬疑', '都市异能', '玄幻'];
let chosen = null;
for (const w of wanted) {
  const el = page.getByText(w, { exact: true }).first();
  if (await el.count()) {
    await el.click();
    chosen = w;
    break;
  }
}
await page.waitForTimeout(2500);
await shot(page, 'FLOW-position-after-category');
const afterCat = await page.evaluate(() => (document.body.innerText || '').slice(0, 1600));
console.log('CHOSEN', chosen, 'AFTER_CATEGORY', afterCat);
fs.writeFileSync(OUT, JSON.stringify({ pid, chosen, afterChannel, afterCat, errors: summarize(logs) }, null, 2), 'utf-8');
await browser.close();
