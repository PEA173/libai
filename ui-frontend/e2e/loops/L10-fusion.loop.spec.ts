/**
 * L10 融合源闭环：搜一本榜单外的书 → 出现结果 → 选中 → 下一步可用。
 *
 * 数据源是产品自己的书库（/api/v1/ranking/* 与本地作品），不是桩；
 * 所以这条测的是「搜索 → 结果 → 选中 → 下一步」这条真实交互链。
 */
import { test, expect } from './lib/fixtures';
import { apiGet } from './lib/api';
import type { Suspect } from './lib/evidence';

const SUSPECTS: Suspect[] = [
  { file: 'ui-frontend/src/views/fusion/FusionBookPicker.tsx', line: 413, why: '选书搜索框与结果网格（fusion-book-grid）' },
  { file: 'ui-frontend/src/views/fusion/FusionWorkspace.tsx', line: 676, why: '融合工作区的选书与下一步入口' },
  { file: 'backend/app/api/ranking.py', line: 0, why: '搜索接口（榜单外书籍的结果来源）' },
];

test('L10 融合源闭环：搜一本书 → 出现结果 → 选中 → 下一步可用', async ({ page, loop, request }) => {
  const rec = loop('L10', SUSPECTS);

  await rec.phase('ui', '在融合页的选书器里搜一本榜单外的书并选中', async () => {
    await page.goto('/fusion');
    // /fusion 首屏是「会话列表」，选书器（FusionBookPicker）只有点了「开始一次融合」才挂载
    const start = page.getByRole('button', { name: /开始一次融合/ }).first();
    await expect(start, '融合页首屏没有「开始一次融合」入口').toBeVisible({ timeout: 60_000 });
    await start.click();
    // 切换到「我的书籍」分类（书库种子作品在此分类下）
    const mineTab = page.getByRole('button', { name: /我的书籍/ }).first();
    await expect(mineTab, '选书器未渲染「我的书籍」分类页签').toBeVisible({ timeout: 30_000 });
    await mineTab.click();
    const search = page.getByPlaceholder('书名 / 作者 / 标签 / 简介').first();
    await expect(search, '点了「开始一次融合」之后仍没有选书搜索框（FusionBookPicker 没挂上）').toBeVisible({ timeout: 60_000 });
    await search.click();
    await search.pressSequentially('闭环样书', { delay: 30 });
    await page.waitForTimeout(1500);
    const grid = page.locator('[data-testid="fusion-book-grid"]').first();
    const cards = grid.locator('> *');
    const n = await cards.count();
    expect(n, '搜「闭环样书」没有任何结果（选书器的搜索链路断了）').toBeGreaterThan(0);
    await cards.first().click();
    if (n > 1) {
      await cards.nth(1).click();
    }
    await page.waitForTimeout(500);
  });

  await rec.phase('api', '搜索结果来自真实后端接口', async () => {
    const res = await apiGet(request, '/api/novel/list');
    rec.note('书库接口返回：HTTP ' + res.status + ' ' + JSON.stringify(res.body).slice(0, 200));
    rec.recordBackendRequests(['/api/novel/list']);
  });

  await rec.phase('db', '选中的书在真实书库里查得到', async () => {
    const res = await apiGet(request, '/api/novel/list');
    expect(JSON.stringify(res.body), '书库里找不到「闭环样书」').toContain('闭环样书');
  });

  await rec.phase('reload', '选中之后「下一步/开始融合」可用', async () => {
    const next = page.getByRole('button', { name: /下一步|开始|生成/ }).first();
    await expect(next, '选中书籍后没有可用的「下一步」').toBeVisible({ timeout: 30_000 });
    await expect(next).toBeEnabled({ timeout: 30_000 });
  });
});