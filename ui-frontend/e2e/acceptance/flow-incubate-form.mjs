// 孵化工作区：逐阶段盘点可见表单控件（用于后续真实填写）
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'flow-incubate-form.json');
const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
await goto(page, '/', { wait: 4000 });
// 找最近一个孵化项目 id（从 localStorage 同步库读）
const pids = await page.evaluate(async () => {
  const out = [];
  for (const key of Object.keys(localStorage)) {
    if (key.includes('incubat') || key.includes('project')) out.push({ key, value: (localStorage.getItem(key) || '').slice(0, 300) });
  }
  return out;
});
console.log('localStorage keys:', JSON.stringify(pids).slice(0, 1000));
const url = await page.evaluate(async () => {
  // 从既有项目链接推断：打开 /incubate 会重定向到最近项目
  const r = await fetch('/incubate', { redirect: 'manual' });
  return r.status;
});
console.log('incubate status', url);
await goto(page, '/incubate', { wait: 6000 });
const pid = (page.url().match(/incubate\/([^/]+)\/workspace/) || [])[1];
console.log('pid', pid);

const stages = ['创作来源', '分类与标签', '书名与简介', '世界观', '金手指', '核心人设', '主线大纲', '孵化完成'];
const result = { pid, stages: {} };
for (const stage of stages) {
  resetLogs(logs);
  const target = page.getByText(stage, { exact: true }).first();
  if (await target.count()) {
    await target.click();
    await page.waitForTimeout(1800);
  }
  const info = await page.evaluate(() => {
    const visible = (el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    };
    const controls = [...document.querySelectorAll('input, textarea, select, [contenteditable="true"]')]
      .filter(visible)
      .map((el) => ({
        tag: el.tagName.toLowerCase(),
        type: el.getAttribute('type') || '',
        placeholder: el.getAttribute('placeholder') || '',
        value: (el.value || '').slice(0, 40),
        aria: el.getAttribute('aria-label') || '',
        nearby: (el.closest('label, [class*="field"], [class*="form-item"]')?.innerText || '').slice(0, 80).replace(/\s+/g, ' '),
      }));
    const buttons = [...document.querySelectorAll('button')].filter(visible).map((b) => (b.innerText || b.getAttribute('aria-label') || '').trim()).filter(Boolean);
    return { controls, buttons, textHead: (document.body.innerText || '').slice(300, 1400) };
  });
  await shot(page, `FLOW-incubate-stage-${stage}`);
  result.stages[stage] = { ...info, errors: summarize(logs).apiErrors };
}
fs.writeFileSync(OUT, JSON.stringify(result, null, 2), 'utf-8');
console.log(JSON.stringify(result, null, 2).slice(0, 8000));
await browser.close();
