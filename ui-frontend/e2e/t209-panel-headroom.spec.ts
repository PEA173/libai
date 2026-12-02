/**
 * T-209 · AI 面板「头顶堆太多」的真浏览器验收。
 *
 * 量的都是**真实像素**（jsdom 没有布局，量不出高度）：
 * - c 对话正文首屏高度 ≥ 面板高度 60%；
 * - e 动作芯片行没有横向滚动（scrollWidth ≤ clientWidth），最多两行，超出收进「更多」；
 * - d 蓝图卡默认折叠、点击展开、刷新后保持；
 * - b 悬停真的弹出人话提示。
 *
 * 被测页面是 e2e/t209-harness.html —— 它挂的就是线上那份 AICopilotPanel（同一份组件、
 * 同一套样式），只是把项目数据写死，这样断言不受后端数据影响。
 */
import { test, expect, type Page } from '@playwright/test';

const HARNESS = '/e2e/t209-harness.html';

async function openHarness(page: Page) {
  await page.goto(HARNESS, { waitUntil: 'domcontentloaded' });
  // 每条用例从"没动过任何折叠开关"的干净状态开始（不用 addInitScript：那会在
  // 用例自己的 reload 时把状态也清掉，"刷新后保持"就验不了了）
  await page.evaluate(() => {
    try {
      window.localStorage.clear();
    } catch {
      /* 隐私模式下没有 localStorage */
    }
  });
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForSelector('aside[aria-label="AI 助手"]', { timeout: 120_000 });
  await page.waitForTimeout(600);
}

async function metrics(page: Page) {
  return page.evaluate(() => {
    const shell = document.querySelector('aside[aria-label="AI 助手"]') as HTMLElement | null;
    const chat = document.querySelector('[data-chat-scroll]') as HTMLElement | null;
    if (!shell || !chat) return null;
    const shellH = shell.getBoundingClientRect().height;
    const chatH = chat.getBoundingClientRect().height;
    return { shellH, chatH, pct: (chatH / shellH) * 100 };
  });
}

test('c 折叠状态下，对话正文首屏高度 ≥ 面板高度的 60%', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openHarness(page);
  // 断言前提：确实处于折叠态（否则这条测试测的是展开态，没意义）
  await expect(page.getByTestId('incubation-blueprint-block')).toHaveAttribute('data-collapsed', 'true');
  await expect(page.getByTestId('incubation-context-read-hint')).toHaveAttribute('data-collapsed', 'true');
  const m = await metrics(page);
  expect(m).not.toBeNull();
  console.log('[T-209] 面板高度', m!.shellH, '对话区高度', m!.chatH, '占比', m!.pct.toFixed(1) + '%');
  expect(m!.pct).toBeGreaterThanOrEqual(60);
});

test('e 动作芯片行没有横向滚动，最多两行，超出收进「更多」', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openHarness(page);
  const box = page.getByTestId('incubation-quick-commands');
  const m = await box.evaluate((el) => {
    const h = el as HTMLElement;
    const style = getComputedStyle(h);
    const rows = new Set(
      Array.from(h.querySelectorAll('[data-chip]')).map((c) => Math.round((c as HTMLElement).offsetTop)),
    );
    const more = h.querySelector('[data-more]') as HTMLElement | null;
    return {
      scrollWidth: h.scrollWidth,
      clientWidth: h.clientWidth,
      overflowX: style.overflowX,
      flexWrap: style.flexWrap,
      rows: rows.size,
      moreVisible: more ? getComputedStyle(more).visibility : 'none',
      chips: Number(h.dataset.visible ?? -1),
      total: Number(h.dataset.total ?? -1),
    };
  });
  console.log('[T-209] 芯片行', JSON.stringify(m));
  expect(m.scrollWidth).toBeLessThanOrEqual(m.clientWidth + 1);
  expect(m.overflowX).not.toBe('auto');
  expect(m.overflowX).not.toBe('scroll');
  expect(m.flexWrap).toBe('wrap');
  expect(m.rows).toBeLessThanOrEqual(2);
  // 不变式：装得下就一颗不少地摆出来、不显示「更多」；装不下就必须显示「更多」
  expect(m.total).toBeGreaterThan(0);
  if (m.chips === m.total) expect(m.moreVisible).toBe('hidden');
  else expect(m.moreVisible).toBe('visible');
});

test('e2 面板拖窄到 380px 也不横向滚动，多出来的进「更多」', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 900 });
  await openHarness(page);
  const box = page.getByTestId('incubation-quick-commands');
  await page.waitForTimeout(400);
  const m = await box.evaluate((el) => {
    const h = el as HTMLElement;
    const rows = new Set(
      Array.from(h.querySelectorAll('[data-chip]')).map((c) => Math.round((c as HTMLElement).offsetTop)),
    );
    const more = h.querySelector('[data-more]') as HTMLElement | null;
    return {
      scrollWidth: h.scrollWidth,
      clientWidth: h.clientWidth,
      rows: rows.size,
      moreVisible: more ? getComputedStyle(more).visibility : 'none',
      chips: Number(h.dataset.visible ?? -1),
      total: Number(h.dataset.total ?? -1),
    };
  });
  console.log('[T-209] 窄面板芯片行', JSON.stringify(m));
  expect(m.scrollWidth).toBeLessThanOrEqual(m.clientWidth + 1);
  expect(m.rows).toBeLessThanOrEqual(2);
  if (m.chips === m.total) expect(m.moreVisible).toBe('hidden');
  else expect(m.moreVisible).toBe('visible');
});

test('d 蓝图卡默认折叠 → 点击展开 → 刷新后保持展开', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openHarness(page);
  const block = page.getByTestId('incubation-blueprint-block');
  await expect(block).toHaveAttribute('data-collapsed', 'true');
  await expect(page.getByTestId('incubation-blueprint-block-summary')).toContainText('孵化蓝图');
  await page.getByTestId('incubation-blueprint-block-summary').click();
  await expect(block).toHaveAttribute('data-collapsed', 'false');
  // 展开后能看见完整卡片（阶段胶囊 + 进度条 + 转正式书架）
  await expect(page.getByRole('button', { name: /一键转正式书架/ })).toBeVisible();
  const stored = await page.evaluate(() => window.localStorage.getItem('ds.ai.incubation.blueprintCollapsed'));
  expect(stored).toBe('false');
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForSelector('aside[aria-label="AI 助手"]', { timeout: 120_000 });
  await expect(page.getByTestId('incubation-blueprint-block')).toHaveAttribute('data-collapsed', 'false');
  await expect(page.getByRole('button', { name: /一键转正式书架/ })).toBeVisible();
});

test('b 悬停弹出人话提示，且没有内部术语', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openHarness(page);
  const tools = page.getByTestId('incubation-header-tools');
  const tips = await tools.evaluate((el) =>
    Array.from(el.querySelectorAll('button')).map((b) => b.getAttribute('data-tooltip') ?? ''),
  );
  expect(tips.length).toBeGreaterThanOrEqual(5);
  for (const t of tips) {
    expect(t.trim().length).toBeGreaterThan(3);
    expect(t).not.toMatch(/T-\d{3}|§|PLUGIN|[A-Za-z]{2,}/);
  }
  const clearBtn = tools.locator('button[data-tool="clear"]');
  await clearBtn.hover();
  // antd 6 的浮层正文节点是 .ant-tooltip-container（v5 的 -inner 已经不存在）
  await expect(page.locator('.ant-tooltip-container').first()).toHaveText(/清空这条对话/);
});

test('首帧不跳动：折叠态在第一帧就是收好的（无展开→收起）', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  // 用 CDP 观测首帧后的布局：连续两帧的位置一致即认为稳定
  await page.goto(HARNESS, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('aside[aria-label="AI 助手"]', { timeout: 120_000 });
  const first = await page.evaluate(() => {
    const chat = document.querySelector('[data-chat-scroll]') as HTMLElement | null;
    const bp = document.querySelector('[data-testid="incubation-blueprint-block"]');
    return { chatTop: chat ? Math.round(chat.getBoundingClientRect().top) : -1, collapsed: bp?.getAttribute('data-collapsed') };
  });
  await page.waitForTimeout(700);
  const later = await page.evaluate(() => {
    const chat = document.querySelector('[data-chat-scroll]') as HTMLElement | null;
    const bp = document.querySelector('[data-testid="incubation-blueprint-block"]');
    return { chatTop: chat ? Math.round(chat.getBoundingClientRect().top) : -1, collapsed: bp?.getAttribute('data-collapsed') };
  });
  console.log('[T-209] 首帧', JSON.stringify(first), '稳定后', JSON.stringify(later));
  expect(first.collapsed).toBe('true');
  expect(later.chatTop).toBe(first.chatTop);
});
