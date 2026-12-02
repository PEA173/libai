// 设置补充：字体应用/恢复、插件开关、Obsidian 检测
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'settings-extras.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 800));
};

// ---------- 字体 ----------
resetLogs(logs);
await goto(page, '/settings?tab=fonts', { wait: 6000 });
const fontInfo = await page.evaluate(() => ({
  text: (document.body.innerText || '').slice(400, 1400),
  buttons: [...document.querySelectorAll('button')].filter((b) => b.getBoundingClientRect().width > 0).map((b) => (b.innerText || b.getAttribute('aria-label') || '').trim()).filter(Boolean).slice(-30),
  current: getComputedStyle(document.body).fontFamily,
}));
rec('FONT-page', fontInfo);
// 尝试点第一个字体卡/项
const fontItem = page.locator('.ant-card, [class*="font-item"], [class*="font-card"]').filter({ hasText: /字体|Serif|Sans|楷|宋|黑/ }).first();
let applied = false;
if (await fontItem.count()) {
  const btn = fontItem.locator('button').filter({ hasText: /应用|使用|选择/ }).first();
  if (await btn.count()) {
    resetLogs(logs);
    await btn.click();
    applied = true;
  } else {
    await fontItem.click().catch(() => {});
    applied = true;
  }
  await page.waitForTimeout(2500);
}
const afterFont = await page.evaluate(() => ({ body: getComputedStyle(document.body).fontFamily, text: (document.body.innerText || '').match(/当前字体[^\n]*/)?.[0] || '' }));
await shot(page, 'FONT-after');
rec('FONT-apply', { applied, afterFont, api: logs.api.filter((a) => a.method !== 'GET'), errors: summarize(logs) });
const restore = page.getByText('恢复默认字体', { exact: false }).first();
if (await restore.count()) {
  await restore.click();
  await page.waitForTimeout(1500);
  rec('FONT-restore', { body: await page.evaluate(() => getComputedStyle(document.body).fontFamily) });
}

// ---------- 插件 ----------
resetLogs(logs);
await goto(page, '/plugins', { wait: 6000 });
const pluginInfo = await page.evaluate(() => ({
  text: (document.body.innerText || '').slice(300, 1400),
  switches: [...document.querySelectorAll('.ant-switch')].length,
}));
rec('PLUGIN-page', pluginInfo);
const sw = page.locator('.ant-switch').first();
if (await sw.count()) {
  resetLogs(logs);
  await sw.click();
  await page.waitForTimeout(3000);
  const state = await page.evaluate(() => ({
    switches: [...document.querySelectorAll('.ant-switch')].map((e) => e.getAttribute('aria-checked')),
    text: (document.body.innerText || '').slice(300, 1000),
  }));
  await shot(page, 'PLUGIN-toggle');
  rec('PLUGIN-toggle', { ...state, api: logs.api.filter((a) => a.method !== 'GET'), toast: await page.evaluate(() => [...document.querySelectorAll('.ant-message-notice-content')].map((e) => e.innerText)), errors: summarize(logs) });
}

// ---------- Obsidian ----------
resetLogs(logs);
await goto(page, '/settings?tab=obsidian', { wait: 6000 });
const detect = page.getByText('自动检测本机 Obsidian', { exact: false }).first();
if (await detect.count()) {
  await detect.click();
  await page.waitForTimeout(5000);
  const state = await page.evaluate(() => ({
    messages: [...document.querySelectorAll('.ant-message-notice-content, .ant-notification-notice')].map((e) => (e.innerText || '').trim()).filter(Boolean),
    text: (document.body.innerText || '').slice(300, 900),
  }));
  await shot(page, 'OBSIDIAN-detect');
  rec('OBSIDIAN-detect', { ...state, api: logs.api.filter((a) => a.method !== 'GET'), errors: summarize(logs) });
} else rec('OBSIDIAN-detect', { found: false });
await browser.close();
