/**
 * T-471 · 通知弹窗真机用例（Playwright + 本机 Chrome）
 *
 * 分工：落位与互斥的语义断言在 vitest（src/components/ai/__tests__/t471.approvalNotice.test.tsx）；
 * 这里只做**只有真机才能回答**的两件事：
 *   1. 宽度红线：320 / 1440 两档窗口下，弹窗 rect 不得越过 innerWidth / innerHeight（红线：任何卡片不得超出窗口）；
 *   2. 验收截图：面板收起时的弹窗、点允许后的回执、两条工单的「还有 1 条」。
 * 组件是真的（ApprovalHost + AIWriteApprovalNotice），只是把 client.get/post 离线答复了。
 */
import { expect, test } from '@playwright/test';

const SHOTS = '../docs/screenshots';

const NOTICE = '[data-testid="ai-write-approval-notice"]';

type Box = { left: number; top: number; right: number; bottom: number; width: number; height: number; vw: number; vh: number };

const measure = async (page: import('@playwright/test').Page): Promise<Box> => page.evaluate((sel) => {
  const el = document.querySelector(sel) as HTMLElement;
  const r = el.getBoundingClientRect();
  return {
    left: Math.round(r.left),
    top: Math.round(r.top),
    right: Math.round(r.right),
    bottom: Math.round(r.bottom),
    width: Math.round(r.width),
    height: Math.round(r.height),
    vw: window.innerWidth,
    vh: window.innerHeight,
  };
}, NOTICE);

for (const vp of [{ width: 320, height: 720 }, { width: 1440, height: 900 }]) {
  test(`${vp.width}×${vp.height}：面板收起时通知弹窗不超出窗口`, async ({ page }) => {
    await page.setViewportSize(vp);
    await page.goto('/t471-harness.html?panel=closed&count=1');
    await page.waitForSelector(NOTICE);

    const box = await measure(page);
    console.log('[T-471 width] ' + vp.width + '×' + vp.height + ' ⇒ ' + JSON.stringify(box));

    expect(box.right).toBeLessThanOrEqual(box.vw);
    expect(box.bottom).toBeLessThanOrEqual(box.vh);
    expect(box.left).toBeGreaterThanOrEqual(0);
    expect(box.top).toBeGreaterThanOrEqual(0);
    expect(box.width).toBeGreaterThan(0);
    expect(box.height).toBeGreaterThan(0);
  });
}

test('面板收起：弹窗落在右下角，且是唯一一处（面板里没有卡片）', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/t471-harness.html?panel=closed&count=1');
  await page.waitForSelector(NOTICE);

  expect(await page.locator('[data-testid="ai-write-approval-card"]').count()).toBe(0);
  expect(await page.locator(NOTICE).count()).toBe(1);

  const box = await measure(page);
  /* 右下：离右/下边缘都只有 12px 的间距，不压主操作区 */
  expect(box.vw - box.right).toBe(12);
  expect(box.vh - box.bottom).toBe(12);

  await page.screenshot({ path: SHOTS + '/t471-1-notice-panel-closed.png' });
  console.log('[T-471 shot] 面板收起时的通知弹窗 ⇒ ' + SHOTS + '/t471-1-notice-panel-closed.png');
});

test('点允许：真的发出 POST .../approve，弹窗消失并给出回执', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/t471-harness.html?panel=closed&count=1');
  await page.waitForSelector(NOTICE);

  await page.getByTestId('ai-write-approval-notice-allow').click();

  await expect(page.locator('.ant-message')).toBeVisible();
  await expect(page.locator(NOTICE)).toHaveCount(0);
  await expect(page.getByTestId('t471-decide-log')).toContainText('/agent/write-permission/tickets/wt-1/approve');
  await expect(page.locator('.ant-message')).toContainText('已允许');

  await page.screenshot({ path: SHOTS + '/t471-2-after-allow-receipt.png' });
  console.log('[T-471 shot] 点允许后的回执 ⇒ ' + SHOTS + '/t471-2-after-allow-receipt.png');
});

test('两条工单：只画 1 张 + 「还有 1 条待确认」', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/t471-harness.html?panel=closed&count=2');
  await page.waitForSelector(NOTICE);

  expect(await page.locator(NOTICE).count()).toBe(1);
  await expect(page.getByTestId('ai-write-approval-notice-more')).toHaveText('还有 1 条待确认');
  await expect(page.locator(NOTICE)).toHaveAttribute('data-ticket-id', 'wt-1');

  await page.screenshot({ path: SHOTS + '/t471-3-two-tickets-more-1.png' });
  console.log('[T-471 shot] 两条工单的「还有 1 条」 ⇒ ' + SHOTS + '/t471-3-two-tickets-more-1.png');

  /* 处理掉第一条 ⇒ 自动切到第二条（不是一起收掉） */
  await page.getByTestId('ai-write-approval-notice-allow').click();
  await expect(page.locator(NOTICE)).toHaveAttribute('data-ticket-id', 'wt-2');
  await expect(page.getByTestId('ai-write-approval-notice-more')).toHaveCount(0);
});

test('面板从关到开：弹窗消失，卡片改在面板输入区上方（同一工单只在一处）', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/t471-harness.html?panel=closed&count=1');
  await page.waitForSelector(NOTICE);

  await page.getByTestId('t471-toggle-panel').click();
  await page.setViewportSize({ width: 1440, height: 901 });
  await page.waitForSelector('[data-testid="ai-write-approval-card"]');

  const docked = await page.evaluate(() => {
    const card = document.querySelector('[data-testid="ai-write-approval-card"]') as HTMLElement | null;
    const dock = card ? card.closest('[data-testid="ai-write-approval-dock"]') : null;
    return {
      inDock: !!dock,
      cards: document.querySelectorAll('[data-testid="ai-write-approval-card"]').length,
      notices: document.querySelectorAll('[data-testid="ai-write-approval-notice"]').length,
    };
  });
  console.log('[T-471 互斥] ' + JSON.stringify(docked));
  expect(docked.inDock).toBe(true);
  expect(docked.cards).toBe(1);
  expect(docked.notices).toBe(0);
});
/**
 * 真应用页面（不是实测台）：只把 GET pending 这一个响应换成「有一条工单」，
 * 其余一切照真应用跑 —— 证明浮层落在现有层之上、不越窗口、z 序在 2100 家族。
 */
test('真应用页面：面板收起时通知弹窗落在右下（z 序 2100，不超窗口）', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });

  const now = Math.floor(Date.now() / 1000);
  await page.route('**/api/agent/write-permission/pending', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({
      code: 0,
      message: 'ok',
      data: {
        items: [{
          ticket_id: 'wt-real-1',
          tool: 'write',
          tool_label: 'write: file_path: backend/data/novel/第一章.md',
          summary: ['file_path: backend/data/novel/第一章.md'],
          target_path: 'backend/data/novel/第一章.md',
          status: 'pending',
          status_text: '等你确认',
          created_at: now - 8,
          expires_at: now + 300,
          action_kind: 'write',
          command: '',
          cwd: null,
          target_exists: false,
          touches_outside_workspace: false,
          arguments: { file_path: 'backend/data/novel/第一章.md', content: '第一行' },
          arguments_truncated: false,
          arguments_original_length: 40,
          expires_in_s: 300,
        }],
      },
    }),
  }));

  await page.goto('/');
  await page.waitForSelector(NOTICE, { timeout: 60_000 });

  const info = await page.evaluate((sel) => {
    const el = document.querySelector(sel) as HTMLElement;
    const r = el.getBoundingClientRect();
    return {
      zIndex: getComputedStyle(el).zIndex,
      right: Math.round(r.right),
      bottom: Math.round(r.bottom),
      vw: window.innerWidth,
      vh: window.innerHeight,
    };
  }, NOTICE);
  console.log('[T-471 真应用] ' + JSON.stringify(info));

  expect(info.zIndex).toBe('2100');
  expect(info.right).toBeLessThanOrEqual(info.vw);
  expect(info.bottom).toBeLessThanOrEqual(info.vh);
  /* 全局面板此时是收起的 ⇒ 面板里不许同时挂卡片（互斥） */
  expect(await page.locator('[data-testid="ai-write-approval-card"]').count()).toBe(0);

  await page.screenshot({ path: SHOTS + '/t471-4-real-app-notice.png' });
  console.log('[T-471 shot] 真应用页面里的通知弹窗 ⇒ ' + SHOTS + '/t471-4-real-app-notice.png');
});
