// L4：孵化项目 → 一键转正式书架（蓝图最小数据用同步接口落盘，转换动作走真实 UI）
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'l4-incubate-convert.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const BASE = 'http://127.0.0.1:8123';
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 700));
};

// 1) 选一个未关联正式作品的项目并补齐最小蓝图
const list = await (await fetch(`${BASE}/api/incubate/sync/projects`)).json();
const projects = (list.projects || []).map((s) => JSON.parse(s));
const target = projects.find((p) => !p.linked_novel_id);
if (!target) throw new Error('没有可转换的孵化项目');
target.project_name = '[E2E-验收] 星海拾遗·孵化';
target.blueprint = {
  ...(target.blueprint || {}),
  title: '星海拾遗·孵化',
  intro: '验收测试：从孵化项目一键转正式作品，验证蓝图、人物与大纲随书落地。',
  one_liner: '潮汐信标重启后，林舟与苏晚追查父亲留下的坐标。',
  genre: '都市',
  channel: '男频',
  category: '都市',
  core_genres: ['都市', '悬疑'],
  key_tags: ['悬疑', '潮汐'],
  story_core: '潮汐信标十二年后重启，牵出父辈旧案。',
  author: '验收测试',
};
target.last_saved_at = new Date().toISOString();
const put = await fetch(`${BASE}/api/incubate/sync/projects/${target.project_id}`, {
  method: 'PUT',
  headers: { 'content-type': 'application/json' },
  body: JSON.stringify({ data: JSON.stringify(target) }),
});
rec('SEED-incubate', { pid: target.project_id, status: put.status });

const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
resetLogs(logs);
await goto(page, `/incubate/${target.project_id}/workspace`, { wait: 8000 });
let dockText = '';
let hasConvert = false;
for (let i = 0; i < 20; i++) {
  await page.waitForTimeout(2000);
  dockText = await page.evaluate(() => (document.body.innerText || '').slice(0, 1600));
  hasConvert = dockText.includes('一键转正式书架');
  if (hasConvert) break;
}
await shot(page, 'L4-incubate-dock');
rec('CONV-dock', { hasConvert, waitedSec: 8 + 2 * 20, text: dockText.slice(0, 800) });

const convert = page.getByText('一键转正式书架', { exact: true }).first();
if (await convert.count()) {
  await convert.click();
  await page.waitForTimeout(2000);
  const preview = await page.evaluate(() => {
    const root = document.querySelector('.ant-modal-wrap:not([style*="display: none"])');
    return root ? (root.innerText || '').slice(0, 1200) : null;
  });
  await shot(page, 'L4-incubate-convert-preview');
  rec('CONV-preview', { preview });

  // 找确认按钮（转入书架 / 确认 / 创建）
  let confirmed = false;
  const root = page.locator('.ant-modal-wrap:not([style*="display: none"])').first();
  for (const re of [/确认转入/, /转入书架/, /确认创建/, /创\s*建/, /确\s*定/]) {
    const btn = root.locator('button').filter({ hasText: re }).first();
    if (await btn.count()) {
      resetLogs(logs);
      await btn.click();
      confirmed = true;
      break;
    }
  }
  await page.waitForTimeout(7000);
  const toast = await page.evaluate(() => [...document.querySelectorAll('.ant-message-notice-content')].map((e) => e.innerText));
  const after = await page.evaluate(() => (document.body.innerText || '').slice(0, 1200));
  await shot(page, 'L4-incubate-convert-after');
  rec('CONV-after', { confirmed, toast, text: after, api: logs.api, errors: summarize(logs) });

  // 服务端核对新书
  const check = await page.evaluate(async () => {
    const j = await (await fetch('/api/novel/list')).json();
    const list = j?.data?.novels || [];
    return list.map((n) => ({ id: n.id, title: n.title, chapters: n.chapter_count, words: n.word_count }));
  });
  rec('CONV-novels', { check });
}
await browser.close();
