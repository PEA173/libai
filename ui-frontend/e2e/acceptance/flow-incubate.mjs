// 孵化工作区直达 vs 站内点击：判定是否为“SPA 导航不换页”
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, summarize, shot, EVIDENCE, resetLogs, BASE } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'flow-incubate.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 500));
};

const snap = async (name) => {
  const s = await page.evaluate(() => ({
    url: location.pathname + location.search,
    text: (document.body.innerText || '').slice(0, 1800),
    mainHtml: (document.querySelector('.ds-editor-main, main, [class*="editor-content"]')?.innerHTML || '').slice(0, 500),
  }));
  await shot(page, name);
  return s;
};

// 先找项目 id
await goto(page, '/', { wait: 5000 });
const projects = await page.evaluate(async () => {
  const r = await fetch('/api/incubate/projects');
  return { status: r.status, body: (await r.text()).slice(0, 800) };
});
rec('PROJECTS-api', projects);

const pid = (projects.body.match(/ip_[a-z0-9_]+/) || [])[0] || 'ip_mwgdljgl_ol1pgb';
resetLogs(logs);
await goto(page, `/incubate/${pid}/workspace`, { wait: 6000 });
const direct = await snap('FLOW-incubate-direct');
rec('INCUBATE-direct', { ...direct, errors: summarize(logs) });

resetLogs(logs);
await goto(page, '/incubate', { wait: 5000 });
const entry = await snap('FLOW-incubate-entry');
rec('INCUBATE-entry', { ...entry, errors: summarize(logs) });

// 点击侧栏/项目列表里的项目（若存在）
const card = page.locator('text=星海拾遗').first();
let clickResult = 'no-card';
if (await card.count()) {
  await card.click();
  await page.waitForTimeout(4000);
  clickResult = 'clicked-star';
} else {
  const firstProject = page.locator('[class*="project-item"], [class*="project-card"], [data-project-id]').first();
  if (await firstProject.count()) {
    await firstProject.click();
    await page.waitForTimeout(4000);
    clickResult = 'clicked-project-generic';
  }
}
const afterClick = await snap('FLOW-incubate-after-click');
rec('INCUBATE-click', { clickResult, ...afterClick, errors: summarize(logs) });
await browser.close();
