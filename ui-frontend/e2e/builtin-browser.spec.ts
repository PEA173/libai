import { test, expect, type Page } from '@playwright/test';

/**
 * 内置浏览器端到端验收（真后端 Playwright Chromium + 前端 canvas 屏幕流）。
 *
 * 覆盖 2026-10-05 的五处修复：
 *   1. 新建标签页 = 内置浏览器标签，面包屑显示「内置浏览器」
 *   2. 地址栏中文/搜索词走必应回退（不再报「不是有效的网址」）
 *   3. 地址栏网址直接打开
 *   4. 刷新后浏览器标签仍在（localStorage 持久化）
 *   5. 容器尺寸变化后后端视口跟随（resize 缓存字段同步）
 *
 * 依赖正在运行的前后端：前端 5200（playwright.config 的 reuseExistingServer）、
 * 后端 8000（/api/browser 由 vite 代理）。
 */

const ADDRESS = 'input[placeholder="输入网址或搜索内容"]';

/** 点标签条右端「+」新开一个内置浏览器标签，返回其 key。 */
async function openBrowserTab(page: Page): Promise<string> {
  await page.goto('/');
  await page.waitForLoadState('domcontentloaded');
  await page.getByRole('button', { name: '新建标签页' }).first().click();
  await page.waitForURL(/\/browser\/browser-\d+/, { timeout: 15_000 });
  return new URL(page.url()).pathname.split('/').pop() as string;
}

test.describe('内置浏览器', () => {
  test('新建标签页打开内置浏览器，面包屑显示「内置浏览器」', async ({ page }) => {
    const key = await openBrowserTab(page);

    await expect(page.locator('.ds-breadcrumb-current')).toHaveText('内置浏览器');
    await expect(page.locator(ADDRESS)).toBeVisible();
    await expect(page.locator(`.ds-editor-tab[data-tab-key="${key}"]`)).toBeVisible();
  });

  test('地址栏输入中文走必应搜索回退', async ({ page }) => {
    const key = await openBrowserTab(page);

    await page.locator(ADDRESS).fill('天气');
    await page.locator(ADDRESS).press('Enter');

    // 标签名跟随网页标题 → 必应结果页标题含「天气」
    await expect(
      page.locator(`.ds-editor-tab[data-tab-key="${key}"] .ds-editor-tab-label`),
    ).toContainText('天气', { timeout: 30_000 });
    await expect(page.locator('body')).not.toContainText('不是有效的网址');
  });

  test('地址栏输入网址直接打开', async ({ page }) => {
    const key = await openBrowserTab(page);

    await page.locator(ADDRESS).fill('example.com');
    await page.locator(ADDRESS).press('Enter');

    await expect(
      page.locator(`.ds-editor-tab[data-tab-key="${key}"] .ds-editor-tab-label`),
    ).toContainText('Example Domain', { timeout: 30_000 });
  });

  test('刷新后内置浏览器标签仍在', async ({ page }) => {
    const key = await openBrowserTab(page);

    await page.reload();
    await expect(page.locator(`.ds-editor-tab[data-tab-key="${key}"]`)).toBeVisible({
      timeout: 15_000,
    });
    await expect(page.locator('.ds-breadcrumb-current')).toHaveText('内置浏览器');
  });

  test('致命错误后可原地重试，不必整页刷新', async ({ page }) => {
    // 第一次建页注入 503，逼出「内置浏览器无法启动」错误页
    await page.route(
      '**/api/browser/sessions',
      (route) =>
        route.fulfill({
          status: 503,
          contentType: 'application/json',
          body: JSON.stringify({ detail: '浏览器内核不可用（测试注入）' }),
        }),
      { times: 1 },
    );

    await openBrowserTab(page);
    await expect(page.getByText('内置浏览器无法启动')).toBeVisible({ timeout: 15_000 });

    // 放行后续请求，点「重试」→ 局部重连，页面恢复且地址栏可用
    // 注：antd 会在两个汉字间插空格，可访问名实际是「重 试」，故用正则匹配
    await page.unroute('**/api/browser/sessions');
    await page.getByRole('button', { name: /重\s*试/ }).click();
    await expect(page.locator(ADDRESS)).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText('内置浏览器无法启动')).toHaveCount(0);
  });

  test('容器尺寸变化后后端视口跟随', async ({ page }) => {
    await openBrowserTab(page);
    const canvas = page.locator('canvas');

    // 等首帧把视口尺寸写到 DOM 上（data-vp = 后端视口）
    await expect
      .poll(async () => canvas.getAttribute('data-vp'), { timeout: 30_000 })
      .toMatch(/^\d+x\d+$/);
    const before = await canvas.getAttribute('data-vp');

    await page.setViewportSize({ width: 900, height: 700 });
    await expect
      .poll(async () => canvas.getAttribute('data-vp'), { timeout: 30_000 })
      .not.toBe(before);
  });
});
