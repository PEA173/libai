// L0 壳层实机验收：主题 / 7 个一级入口 / 标签页 / 全局 AI / 快捷键 / 层级
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, summarize, shot, writeResult, EVIDENCE, resetLogs, visibleText } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'l0-shell.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const results = [];
const rec = (id, data) => {
  const row = { id, ...data };
  results.push(row);
  fs.appendFileSync(OUT, JSON.stringify(row) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 300));
};
const step = async (id, fn) => {
  try {
    return await fn();
  } catch (e) {
    rec(id, { ok: false, error: String(e).slice(0, 400) });
    return null;
  }
};

await goto(page, '/', { wait: 5000 });

// ---------- 主题 ----------
await step('L0-THEME-baseline', async () => {
  const before = await page.evaluate(() => ({
    dataTheme: document.documentElement.getAttribute('data-theme'),
    darkClass: document.documentElement.classList.contains('dark'),
    bg: getComputedStyle(document.body).backgroundColor,
    fg: getComputedStyle(document.body).color,
  }));
  rec('L0-THEME-baseline', { ok: true, ...before, toggle: await page.locator('button[aria-label="切换深色主题"]').count() });
  return before;
});
await step('L0-THEME-toggle', async () => {
  resetLogs(logs);
  const btn = page.locator('button[aria-label="切换深色主题"], button[aria-label="切换亮色主题"]').first();
  await btn.click();
  await page.waitForTimeout(800);
  const after = await page.evaluate(() => ({
    dataTheme: document.documentElement.getAttribute('data-theme'),
    darkClass: document.documentElement.classList.contains('dark'),
    bg: getComputedStyle(document.body).backgroundColor,
    fg: getComputedStyle(document.body).color,
  }));
  await shot(page, 'L0-theme-after-toggle');
  rec('L0-THEME-toggle', { ok: true, ...after, apiErrors: summarize(logs).apiErrors, pageErrors: summarize(logs).pageErrors });
  return after;
});
await step('L0-THEME-persist', async () => {
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(3000);
  const after = await page.evaluate(() => ({
    dataTheme: document.documentElement.getAttribute('data-theme'),
    darkClass: document.documentElement.classList.contains('dark'),
    bg: getComputedStyle(document.body).backgroundColor,
  }));
  await shot(page, 'L0-theme-after-reload');
  rec('L0-THEME-persist', { ok: true, ...after });
  // 还原浅色，避免影响后续截图
  if (after.darkClass) {
    const btn = page.locator('button[aria-label="切换亮色主题"]').first();
    if (await btn.count()) {
      await btn.click();
      await page.waitForTimeout(600);
    }
  }
  return after;
});

// ---------- 7 个一级入口 ----------
const ACTIVITIES = [
  ['作品', '/'],
  ['孵化项目', '/incubate'],
  ['封面创作', '/cover'],
  ['AI 扫榜/排行榜', '/market'],
  ['漫剧工坊', '/creative/drama'],
  ['素材与灵感', '/inspirations'],
  ['模型与设置', '/settings'],
];
for (const [name, expectPath] of ACTIVITIES) {
  await step(`L0-ACT-${name}`, async () => {
    resetLogs(logs);
    const btn = page.locator(`nav[aria-label="活动项"] button[aria-label="${name}"]`).first();
    if (!(await btn.count())) {
      rec(`L0-ACT-${name}`, { ok: false, error: '找不到一级入口按钮' });
      return;
    }
    await btn.click();
    await page.waitForTimeout(1800);
    const state = await page.evaluate(() => {
      const active = document.querySelector('nav[aria-label="活动项"] button.ds-side-panel-item-active');
      const aside = document.querySelector('aside[aria-label="侧边栏"]');
      return {
        path: location.pathname + location.search,
        activeLabel: active?.getAttribute('aria-label') || null,
        asideVisible: !!aside && aside.getBoundingClientRect().width > 50,
        breadcrumb: document.querySelector('.ds-editor-breadcrumb')?.textContent?.trim().slice(0, 80) || '',
      };
    });
    const s = summarize(logs);
    await shot(page, `L0-act-${name.replace(/[^\w\u4e00-\u9fa5]/g, '_')}`);
    rec(`L0-ACT-${name}`, {
      ok: state.path.startsWith(expectPath) && state.activeLabel === name && state.asideVisible,
      expectPath,
      ...state,
      apiErrors: s.apiErrors,
      pageErrors: s.pageErrors,
    });
  });
}

// ---------- 标签页 ----------
await step('L0-TABS', async () => {
  const labelsBefore = await page.locator('.ds-editor-tab-label').allTextContents();
  const count = await page.locator('.ds-editor-tab').count();
  rec('L0-TABS-open', { ok: count >= 2, count, labels: labelsBefore.slice(0, 12) });
  // 关闭当前激活标签
  const activeTab = page.locator('.ds-editor-tab.ds-editor-tab-active').first();
  const activeCount = await activeTab.count();
  let closedLabel = null;
  if (activeCount) {
    closedLabel = (await activeTab.locator('.ds-editor-tab-label').textContent()) || null;
    const closeBtn = activeTab.locator('button.ds-editor-tab-close').first();
    if (await closeBtn.count()) {
      await closeBtn.click();
      await page.waitForTimeout(1200);
    }
  }
  const afterClose = {
    path: await page.evaluate(() => location.pathname + location.search),
    labels: await page.locator('.ds-editor-tab-label').allTextContents(),
  };
  await shot(page, 'L0-tabs-after-close');
  rec('L0-TABS-close', { ok: !!closedLabel && !afterClose.labels.includes(closedLabel), closedLabel, ...afterClose });
  // 刷新恢复
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(3500);
  const afterReload = {
    path: await page.evaluate(() => location.pathname + location.search),
    labels: await page.locator('.ds-editor-tab-label').allTextContents(),
  };
  const same = JSON.stringify(afterReload.labels) === JSON.stringify(afterClose.labels);
  rec('L0-TABS-restore', { ok: same && afterReload.labels.length > 0, ...afterReload });
});

// ---------- 全局 AI ----------
await step('L0-AI-open', async () => {
  resetLogs(logs);
  const panel = page.locator('.ai-panel').first();
  const visibleBefore = (await panel.count()) && (await panel.boundingBox());
  if (!visibleBefore) {
    const avatar = page.locator('button[aria-label="全局 AI 助手"]').first();
    if (await avatar.count()) {
      await avatar.click();
      await page.waitForTimeout(1200);
    }
  }
  const box = await page.locator('.ai-panel').first().boundingBox().catch(() => null);
  await shot(page, 'L0-ai-panel-open');
  rec('L0-AI-open', { ok: !!box, visibleBefore: !!visibleBefore, box });
});
await step('L0-AI-send', async () => {
  resetLogs(logs);
  const input = page.locator('[data-testid="global-input"] textarea, [data-testid="global-input"]').first();
  const ta = page.locator('[data-testid="global-input"] textarea').first();
  const target = (await ta.count()) ? ta : input;
  await target.click();
  await target.fill('实机验收测试：请用一句话回答“你现在可以正常工作吗？”');
  await page.keyboard.press('Enter');
  const t0 = Date.now();
  let lastLen = 0;
  let stable = 0;
  let answerText = '';
  while (Date.now() - t0 < 90000) {
    await page.waitForTimeout(2000);
    answerText = await page.evaluate(() => {
      const panel = document.querySelector('.ai-panel');
      if (!panel) return '';
      const bubbles = [...panel.querySelectorAll('[class*="message"], [class*="msg"]')];
      return bubbles.map((b) => (b.textContent || '').trim()).join('\n').slice(-4000);
    });
    if (answerText.length > 0 && answerText.length === lastLen) stable += 1;
    else stable = 0;
    lastLen = answerText.length;
    if (stable >= 3 && answerText.length > 40) break;
  }
  const s = summarize(logs);
  const aiCalls = logs.api.filter((a) => /chat|ai\//.test(a.url) && a.method !== 'GET');
  await shot(page, 'L0-ai-after-send');
  rec('L0-AI-send', {
    ok: answerText.length > 20,
    waitedMs: Date.now() - t0,
    answerTail: answerText.slice(-600),
    aiCalls,
    apiErrors: s.apiErrors,
    pageErrors: s.pageErrors,
  });
});

// ---------- 快捷键 ----------
await step('L0-KEYS', async () => {
  const out = {};
  // Ctrl+B 折叠/展开侧栏
  const asideBefore = await page.evaluate(() => !!document.querySelector('aside[aria-label="侧边栏"]'));
  await page.keyboard.press('Control+b');
  await page.waitForTimeout(900);
  const asideAfter = await page.evaluate(() => ({
    expanded: !!document.querySelector('aside[aria-label="侧边栏"]'),
    collapsed: !!document.querySelector('aside[aria-label="侧边栏（已折叠）"]'),
  }));
  out.ctrlB = { asideBefore, ...asideAfter, ok: asideBefore !== asideAfter.expanded };
  await page.keyboard.press('Control+b');
  await page.waitForTimeout(900);
  out.ctrlBRestore = await page.evaluate(() => !!document.querySelector('aside[aria-label="侧边栏"]'));
  // Ctrl+K 打开/关闭 AI
  const aiBefore = await page.locator('.ai-panel').count();
  await page.keyboard.press('Control+k');
  await page.waitForTimeout(800);
  const aiAfter = await page.locator('.ai-panel').count();
  out.ctrlK = { aiBefore, aiAfter, ok: aiBefore !== aiAfter };
  await page.keyboard.press('Control+k');
  await page.waitForTimeout(600);
  // Ctrl+Shift+P 命令面板
  await page.keyboard.press('Control+Shift+p');
  await page.waitForTimeout(900);
  out.palette = await page.evaluate(() => {
    const el = document.querySelector('[class*="command"], [role="dialog"], [role="listbox"]');
    return { found: !!el, text: el?.textContent?.trim().slice(0, 120) || '' };
  });
  await shot(page, 'L0-shortcuts-palette');
  await page.keyboard.press('Escape');
  rec('L0-KEYS', { ok: !!out.ctrlB.ok, ...out });
});

// ---------- 层级 ----------
await step('L0-ZINDEX', async () => {
  const z = await page.evaluate(() => {
    const get = (sel) => {
      const el = document.querySelector(sel);
      if (!el) return null;
      return { z: getComputedStyle(el).zIndex, pos: getComputedStyle(el).position };
    };
    return { aiPanel: get('.ai-panel'), topbar: get('.ds-topbar'), tabRow: get('.ds-editor-tabs') };
  });
  rec('L0-ZINDEX', { ok: true, ...z });
});

writeResult('l0-shell-summary', {
  total: results.length,
  failed: results.filter((r) => r.ok === false),
});
console.log('L0 done', results.length);
await browser.close();
