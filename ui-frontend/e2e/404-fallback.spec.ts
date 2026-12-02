/**
 * 404 兜底路由 E2E
 *
 * 兜底 route（path: '*'）加在 routeConfig 末尾之前的表现：访问不存在的地址时
 * useRoutes 找不到匹配 → children 渲染为空 → 用户看到一片空白，而壳（标题栏/
 * 侧栏/状态栏）还挂着旧页面名，等于「假装还在」。
 *
 * T-410：原来这里查 getByRole('navigation', { name: '活动栏' })。T-408 把活动栏并入侧栏
 * （ActivityBar.tsx 已删）后那个 landmark 不存在，三条用例因此恒红。现在查的是它的继任者：
 * 侧栏里的面板行 nav[aria-label="活动项"]（.ds-side-panel-list）。
 * 结构契约（'*' 必须是最后一条）由 src/workspace/__tests__/fallbackRoute.test.ts 钉，
 * 这里钉真浏览器里的渲染结果，并顺手验证兜底没有把真实路由吞掉。
 */
import { test, expect } from '@playwright/test';
import { blockIncubationWrites } from './blockIncubationWrites';
// MOUNT_TIMEOUT 与 shell-sweep / novel-app 同一口径：lazy 页在 dev server 上首次编译
// 实测会越过默认 5s（本轮两次门禁各有一条红在这里，截图见下）
import { MOUNT_TIMEOUT } from './openProject';

// 与其它门禁 spec 同一口径：跑测试不写开发真库
test.beforeEach(async ({ page }) => {
  await blockIncubationWrites(page);
});

test.describe('404 兜底路由', () => {
  test('不存在的地址渲染 404 页而不是空白', async ({ page }) => {
    await page.goto('/this-route-does-not-exist');

    // antd Result 的 404 状态页真的渲染出来了（空白页时这个节点不存在）
    await expect(page.locator('.ant-result-404')).toBeVisible();
    // exact：副标题「抱歉，您访问的页面不存在」也含这段文字，不限定会撞 strict mode
    await expect(page.getByText('页面不存在', { exact: true })).toBeVisible();
    await expect(page.getByText('抱歉，您访问的页面不存在')).toBeVisible();

    // 壳仍在原位，兜底页不是裸页面
    const panelRows = page.getByRole('navigation', { name: '活动项' });
    await expect(panelRows).toBeVisible();

    // 但壳不替这个页面编归属：它不属于任何活动项，所以三处都不表态
    // （以前回落「作品」，面包屑写「作品 › 梨最好食」、作品图标亮着、侧栏换成作品列表）
    await expect(panelRows.locator('[aria-current="page"]')).toHaveCount(0);
    await expect(page.locator('.ds-side-bar-header')).toHaveText('工作区');
    await expect(page.locator('.ds-breadcrumb-item')).toHaveCount(0);

    // 出口可用：返回首页 → 落回书架
    await page.getByRole('button', { name: '返回首页' }).click();
    await expect(page).toHaveURL(/\/$/);
    // 等的是"书架真挂载上了"，不是"URL 变了"：整页冷编译/vite 重载会把这一段拖到
    // 5s 以外（实测截图：URL 已是 /，DOM 还停在 404 页）。语义没放宽——
    // 仍要求壳把页面名换成书架主页，只是给它挂载的时间。
    await expect(page.locator('.ds-editor-breadcrumb .ds-breadcrumb-current')).toHaveText('书架主页', {
      timeout: MOUNT_TIMEOUT,
    });
    // 回到有主人的地址后，激活项与视图段必须一起回来（少一个就是"关掉了而不是改对了"）
    await expect(panelRows.locator('[aria-current="page"]')).toHaveCount(1);
    await expect(page.locator('.ds-breadcrumb-item')).toHaveText('作品');
  });

  test('兜底不吞真实路由（path  '*' 只吃没匹配上的地址）', async ({ page }) => {
    // 三条真实路由：命中时页面上绝不该出现 404 Result
    for (const path of ['/', '/incubate', '/inspirations']) {
      await page.goto(path);
      await expect(page.locator('.ant-result-404'), `${path} 被兜底路由吞掉了`).toHaveCount(0);
      await expect(page.getByRole('navigation', { name: '活动项' })).toBeVisible();
    }
  });

  test('深一层的不存在地址同样落到 404', async ({ page }) => {
    // 带路径段的前缀混淆场景：/ai 是真实前缀，/ai/not-a-tool 不是任何一条路由
    await page.goto('/ai/not-a-tool');
    await expect(page.locator('.ant-result-404')).toBeVisible();
    await expect(page.getByText('页面不存在', { exact: true })).toBeVisible();
    // 前缀仍在册就仍归那组：归属看的是「这段地址属于哪个视图」，不是「页面存不存在」。
    // 这条钉住的是本次改动没有顺手把前缀匹配改成整表比对。
    // 组名写「模型与设置」：原先承载 /ai 的「AI 能力」活动项已并入 system 组（T-368），
    // /ai 仍在 system.pathPrefixes 里，所以这段地址的主人换了名字、没换归属。
    await expect(page.locator('.ds-breadcrumb-item')).toHaveText('模型与设置');
  });

  test('整段都没登记过的地址（旧书签 /pipeline）不借任何组的归属', async ({ page }) => {
    // /pipeline/* 七页 2026-09-30 已整体删除，书签落到兜底 404。
    // 改动之前它是「作品 › 梨最好食」+ 作品图标亮 + 侧栏换成作品列表——三处冒充。
    await page.goto('/pipeline');
    await expect(page.locator('.ant-result-404')).toBeVisible();
    await expect(
      page.getByRole('navigation', { name: '活动项' }).locator('[aria-current="page"]'),
    ).toHaveCount(0);
    await expect(page.locator('.ds-side-bar-header')).toHaveText('工作区');
    await expect(page.locator('.ds-breadcrumb-item')).toHaveCount(0);
  });
});
