// L2 设置域：10 个 ?tab= 分区 + 模型配置 + Agent 四档权限
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'l2-settings.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 500));
};

const TABS = ['general', 'assistant_mode', 'mobile', 'agent_security', 'mcp', 'plugins', 'fonts', 'shortcuts', 'health', 'obsidian'];
for (const tab of TABS) {
  resetLogs(logs);
  await goto(page, `/settings?tab=${tab}`, { wait: 5000 });
  const st = await page.evaluate(() => {
    const text = (document.body.innerText || '').trim();
    const buttons = [...document.querySelectorAll('button')].map((b) => (b.innerText || b.getAttribute('aria-label') || '').trim()).filter(Boolean).slice(-30);
    return { textTail: text.slice(400, 1600), buttons };
  });
  await shot(page, `L2-settings-${tab}`);
  rec(`SET-${tab}`, { ...st, errors: summarize(logs) });
}

// Agent 四档权限：点击「完全权限」应弹风险确认
resetLogs(logs);
await goto(page, '/settings?tab=agent_security', { wait: 5000 });
const tierTexts = ['无权限', '自动执行', '人工确认', '完全权限'];
const tierInfo = await page.evaluate((texts) => {
  return texts.map((t) => {
    const els = [...document.querySelectorAll('*')].filter((e) => e.children.length === 0 && (e.textContent || '').trim() === t);
    return { t, count: els.length, visible: els.some((e) => e.getBoundingClientRect().width > 0) };
  });
}, tierTexts);
rec('SET-AGENT-tiers', { tierInfo });
const full = page.getByText('完全权限', { exact: true }).first();
if (await full.count()) {
  await full.click();
  await page.waitForTimeout(2000);
  const dialog = await page.evaluate(() => {
    const root = document.querySelector('.ant-modal-wrap:not([style*="display: none"]), .ant-drawer-open');
    return root ? (root.innerText || '').slice(0, 800) : null;
  });
  await shot(page, 'L2-settings-agent-full-warning');
  rec('SET-AGENT-full', { dialog, errors: summarize(logs) });
  // 取消，不改设置
  const cancel = page.locator('.ant-modal-wrap:not([style*="display: none"]) button').filter({ hasText: /取\s*消|关\s*闭/ }).first();
  if (await cancel.count()) await cancel.click().catch(() => {});
} else {
  rec('SET-AGENT-full', { found: false });
}
await browser.close();
