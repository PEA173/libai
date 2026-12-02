// 终端 + Agent 四档权限 + 助手模式（DSH 内核入口）
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'terminal-agent.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 700));
};

await goto(page, '/chapters/1794659231374', { wait: 9000 });

// ---------- 终端 ----------
resetLogs(logs);
await page.locator('span[title^="切换工作台底层控制台"]').first().click().catch(async () => {
  await page.keyboard.press('Control+`');
});
await page.waitForTimeout(1800);
const consoleText = await page.evaluate(() => (document.querySelector('[class*="workbench-console"], [class*="console-panel"]')?.innerText || '').slice(0, 800));
await shot(page, 'TERM-open');
rec('TERM-open', { consoleText, errors: summarize(logs) });

const termTab = page.getByText('终端', { exact: false }).filter({ hasText: '终端' }).first();
if (await termTab.count()) {
  await termTab.click();
  await page.waitForTimeout(1000);
}
const enable = page.getByText('一键启用终端', { exact: false }).first();
if (await enable.count()) {
  await enable.click();
  await page.waitForTimeout(1500);
  rec('TERM-enable', { clicked: true });
}
const input = page.locator('input[placeholder^="输入命令后回车执行"]').first();
rec('TERM-input', { count: await input.count(), visible: await input.isVisible().catch(() => false) });
if (await input.count()) {
  resetLogs(logs);
  await input.fill('echo e2e-terminal-ok && pwd');
  await page.keyboard.press('Enter');
  await page.waitForTimeout(4000);
  const out = await page.evaluate(() => (document.querySelector('[class*="workbench-console"], [class*="console-panel"]')?.innerText || '').slice(-1200));
  await shot(page, 'TERM-exec');
  rec('TERM-exec', { outputTail: out, hasOk: out.includes('e2e-terminal-ok'), api: logs.api.filter((a) => a.url.includes('terminal')), errors: summarize(logs) });
}

// ---------- Agent 四档权限 ----------
await page.locator('button[aria-label="创作 AI 助手（点击展开/收起）"]').first().click();
await page.waitForTimeout(1500);
const trigger = page.locator('[data-testid="permission-trigger"]').first();
rec('PERM-trigger', { count: await trigger.count() });
if (await trigger.count()) {
  await trigger.click();
  await page.waitForTimeout(800);
  const menu = await page.evaluate(() => (document.querySelector('[data-testid="permission-menu"]')?.innerText || '').slice(0, 600));
  await shot(page, 'PERM-menu');
  rec('PERM-menu', { menu });
  // 切到仅可查看
  const ro = page.locator('[data-testid="permission-tier-read_only"]').first();
  if (await ro.count()) {
    resetLogs(logs);
    await ro.click();
    await page.waitForTimeout(1500);
    const label = await page.locator('[data-testid="permission-current-label"]').first().innerText().catch(() => '');
    rec('PERM-read-only', { label, api: logs.api, errors: summarize(logs) });
  }
  // 切回工作区内修改
  await trigger.click();
  await page.waitForTimeout(500);
  const ww = page.locator('[data-testid="permission-tier-workspace_write"]').first();
  if (await ww.count()) {
    await ww.click();
    await page.waitForTimeout(1200);
    const label = await page.locator('[data-testid="permission-current-label"]').first().innerText().catch(() => '');
    rec('PERM-restore', { label });
  }
  // 完全权限：应弹风险确认，点取消
  await trigger.click();
  await page.waitForTimeout(500);
  const full = page.locator('[data-testid="permission-tier-full"]').first();
  if (await full.count()) {
    await full.click();
    await page.waitForTimeout(1500);
    const dialog = await page.evaluate(() => {
      const root = document.querySelector('.ant-modal-wrap:not([style*="display: none"])');
      return root ? (root.innerText || '').slice(0, 700) : null;
    });
    await shot(page, 'PERM-full-warning');
    rec('PERM-full', { dialog });
    const cancel = page.locator('.ant-modal-wrap:not([style*="display: none"]) button').filter({ hasText: /取\s*消|关\s*闭/ }).first();
    if (await cancel.count()) await cancel.click().catch(() => {});
  }
}

// ---------- 助手模式（DSH 入口） ----------
resetLogs(logs);
await goto(page, '/settings?tab=assistant_mode', { wait: 6000 });
const modes = await page.evaluate(() => {
  const root = document.querySelector('[data-testid="assistant-modes"]');
  return {
    current: document.querySelector('[data-testid="mode-current"]')?.textContent || '',
    rows: root ? [...root.querySelectorAll('[data-testid^="mode-row-"]')].map((el) => (el.innerText || '').replace(/\s+/g, ' ').slice(0, 160)) : [],
  };
});
await shot(page, 'MODE-list');
rec('MODE-list', { ...modes, errors: summarize(logs) });
// 切到精简再切回标准
const minimal = page.locator('[data-testid="mode-row-minimal"]').first();
if (await minimal.count()) {
  const btn = minimal.locator('button').first();
  await btn.click();
  await page.waitForTimeout(2500);
  const cur = await page.locator('[data-testid="mode-current"]').first().innerText().catch(() => '');
  rec('MODE-switch-minimal', { current: cur, toast: await page.evaluate(() => [...document.querySelectorAll('.ant-message-notice-content')].map((e) => e.innerText)) });
}
const standard = page.locator('[data-testid="mode-row-standard"]').first();
if (await standard.count()) {
  const btn = standard.locator('button').first();
  await btn.click();
  await page.waitForTimeout(2500);
  rec('MODE-switch-standard', { current: await page.locator('[data-testid="mode-current"]').first().innerText().catch(() => '') });
}
await shot(page, 'MODE-after-switch');
await browser.close();
