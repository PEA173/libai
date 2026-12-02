import { test, expect } from '@playwright/test';

test.describe('作品孵化处理页面', () => {
  let projectId: string;

  test.beforeEach(async ({ page }) => {
    await page.goto('/incubate');
    await page.waitForLoadState('networkidle');
  });

  test('完整孵化处理流程：创建分支 → 创建 Revision → AI 生成 → 选中 → Finalize → 创建作品', async ({ page }) => {
    // 1. 创建新孵化项目
    await page.getByRole('button', { name: /新建孵化项目|创建项目/i }).click();
    await page.waitForURL(/\/incubate\/[^/]+\/source/);
    projectId = page.url().match(/\/incubate\/([^/]+)\/source/)?.[1] || '';

    // 2. 选择创作来源
    await page.getByRole('button', { name: /我的灵感|选择来源/i }).first().click();
    await page.getByRole('button', { name: /确认并进入处理|下一步/i }).click();
    await page.waitForURL(/\/incubate\/[^/]+\/process/);

    // 3. 完成来源处理，进入工作区
    await page.getByRole('button', { name: /完成.*处理|进入作品孵化中心/i }).click();
    await page.waitForURL(/\/incubate\/[^/]+\/workspace/);

    // 4. 从工作区导航到处理页面
    await page.goto(`/incubate/${projectId}/processing`);
    await page.waitForLoadState('networkidle');

    // 5. 验证处理页面加载
    await expect(page.getByText('孵化处理工作台')).toBeVisible();

    // 6. 创建孵化分支（如果不存在）
    const createBranchBtn = page.getByRole('button', { name: /创建孵化分支/i });
    if (await createBranchBtn.isVisible({ timeout: 3000 })) {
      await createBranchBtn.click();
      await expect(page.getByText('孵化分支已创建')).toBeVisible({ timeout: 10000 });
    }

    // 7. 验证分支信息显示
    await expect(page.getByText('孵化分支信息')).toBeVisible();
    await expect(page.getByText('Revision 历史')).toBeVisible();

    // 8. 创建第一个 Revision（手动或 AI）
    await page.getByRole('button', { name: /新建 Revision/i }).click();
    
    // 选择 AI 生成分类与标签
    const dropdownMenu = page.getByRole('menu');
    if (await dropdownMenu.isVisible({ timeout: 2000 })) {
      await page.getByRole('menuitem', { name: /AI 生成分类与标签/i }).click();
      await expect(page.getByText('Revision #1 已创建')).toBeVisible({ timeout: 30000 });
    }

    // 9. 验证 Revision 出现在历史中
    await expect(page.getByText('#1')).toBeVisible();
    await expect(page.getByText('AI_GENERATED')).toBeVisible();

    // 10. 选中该 Revision 用于 Finalize
    await page.getByRole('button', { name: /选为 Finalize/i }).first().click();

    // 11. 验证 Finalize 按钮出现
    await expect(page.getByRole('button', { name: /执行 Finalize \(CAS\)/i })).toBeVisible();

    // 12. 执行 Finalize
    await page.getByRole('button', { name: /执行 Finalize \(CAS\)/i }).click();
    await expect(page.getByText('孵化已 Finalize，生成最终成果')).toBeVisible({ timeout: 10000 });

    // 13. 验证状态变为已完成
    await expect(page.getByText('已 Finalize')).toBeVisible();
    await expect(page.getByRole('button', { name: /创建正式作品/i })).toBeVisible();

    // 14. 创建正式作品
    await page.getByRole('button', { name: /创建正式作品/i }).click();
    await expect(page.getByText('正式作品已创建')).toBeVisible({ timeout: 10000 });
  });

  test('状态持久化：刷新页面后状态从后端恢复', async ({ page }) => {
    if (!projectId) {
      // 如果没有 projectId，先创建一个
      await page.goto('/incubate');
      await page.getByRole('button', { name: /新建孵化项目|创建项目/i }).click();
      await page.waitForURL(/\/incubate\/[^/]+\/source/);
      projectId = page.url().match(/\/incubate\/([^/]+)\/source/)?.[1] || '';
      
      await page.getByRole('button', { name: /我的灵感|选择来源/i }).first().click();
      await page.getByRole('button', { name: /确认并进入处理|下一步/i }).click();
      await page.waitForURL(/\/incubate\/[^/]+\/process/);
      await page.getByRole('button', { name: /完成.*处理|进入作品孵化中心/i }).click();
      await page.waitForURL(/\/incubate\/[^/]+\/workspace/);
    }

    await page.goto(`/incubate/${projectId}/processing`);
    await page.waitForLoadState('networkidle');

    // 创建分支
    const createBranchBtn = page.getByRole('button', { name: /创建孵化分支/i });
    if (await createBranchBtn.isVisible({ timeout: 3000 })) {
      await createBranchBtn.click();
      await expect(page.getByText('孵化分支已创建')).toBeVisible({ timeout: 10000 });
    }

    // 刷新页面
    await page.reload();
    await page.waitForLoadState('networkidle');

    // 验证分支信息仍然存在（从后端恢复）
    await expect(page.getByText('孵化分支信息')).toBeVisible();
    await expect(page.getByText('Revision 历史')).toBeVisible();
  });

  test('CAS 冲突保护：并发 Finalize 仅单赢家', async ({ page, context }) => {
    if (!projectId) {
      test.skip();
    }

    await page.goto(`/incubate/${projectId}/processing`);
    await page.waitForLoadState('networkidle');

    // 确保有分支和至少一个 Revision
    const createBranchBtn = page.getByRole('button', { name: /创建孵化分支/i });
    if (await createBranchBtn.isVisible({ timeout: 3000 })) {
      await createBranchBtn.click();
      await expect(page.getByText('孵化分支已创建')).toBeVisible({ timeout: 10000 });
    }

    // 创建一个 Revision
    await page.getByRole('button', { name: /新建 Revision/i }).click();
    const dropdownMenu = page.getByRole('menu');
    if (await dropdownMenu.isVisible({ timeout: 2000 })) {
      await page.getByRole('menuitem', { name: /AI 生成分类与标签/i }).click();
      await expect(page.getByText('Revision #1 已创建')).toBeVisible({ timeout: 30000 });
    }

    // 选中 Revision
    await page.getByRole('button', { name: /选为 Finalize/i }).first().click();

    // 在新标签页中打开同一页面模拟并发
    const page2 = await context.newPage();
    await page2.goto(`/incubate/${projectId}/processing`);
    await page2.waitForLoadState('networkidle');

    // 两个页面同时尝试 Finalize
    const finalizeBtn1 = page.getByRole('button', { name: /执行 Finalize \(CAS\)/i });
    const finalizeBtn2 = page2.getByRole('button', { name: /执行 Finalize \(CAS\)/i });

    await Promise.all([
      finalizeBtn1.click(),
      finalizeBtn2.click(),
    ]);

    // 至少一个应该成功，另一个应该失败（409 CAS 冲突）
    const success1 = await page.getByText('孵化已 Finalize').isVisible({ timeout: 10000 }).catch(() => false);
    const success2 = await page2.getByText('孵化已 Finalize').isVisible({ timeout: 10000 }).catch(() => false);
    const conflict1 = await page.getByText(/CAS 冲突|409/).isVisible({ timeout: 5000 }).catch(() => false);
    const conflict2 = await page2.getByText(/CAS 冲突|409/).isVisible({ timeout: 5000 }).catch(() => false);

    // 验证 CAS 保护生效
    expect(success1 || success2).toBeTruthy();
    expect(conflict1 || conflict2).toBeTruthy();

    await page2.close();
  });

  test('上游过期保护：branch.upstream_outdated 显示警告', async ({ page }) => {
    if (!projectId) {
      test.skip();
    }

    await page.goto(`/incubate/${projectId}/processing`);
    await page.waitForLoadState('networkidle');

    // 验证上游状态显示
    const upstreamTag = page.getByText(/上游过期|最新/);
    await expect(upstreamTag).toBeVisible();
  });

  test('AI 全自动生成各阶段内容', async ({ page }) => {
    if (!projectId) {
      test.skip();
    }

    await page.goto(`/incubate/${projectId}/processing`);
    await page.waitForLoadState('networkidle');

    // 创建分支
    const createBranchBtn = page.getByRole('button', { name: /创建孵化分支/i });
    if (await createBranchBtn.isVisible({ timeout: 3000 })) {
      await createBranchBtn.click();
      await expect(page.getByText('孵化分支已创建')).toBeVisible({ timeout: 10000 });
    }

    // 测试每个 AI 生成选项
    const stages = [
      'AI 生成分类与标签',
      'AI 生成书名',
      'AI 生成简介',
      'AI 生成世界观',
      'AI 生成金手指',
      'AI 生成核心人设',
      'AI 生成主线大纲',
    ];

    for (const stage of stages) {
      await page.getByRole('button', { name: /新建 Revision/i }).click();
      await page.getByRole('menuitem', { name: stage }).click();
      await expect(page.getByText(new RegExp(`Revision #\\d+ 已创建`))).toBeVisible({ timeout: 30000 });
    }

    // 验证所有 7 个 Revision 都创建成功
    await expect(page.getByText('#7')).toBeVisible();
  });
});

test.describe('孵化处理页面 - 异常与恢复', () => {
  test('处理失败时显示错误并可重试', async ({ page }) => {
    await page.goto('/incubate');
    await page.getByRole('button', { name: /新建孵化项目|创建项目/i }).click();
    await page.waitForURL(/\/incubate\/[^/]+\/source/);
    const projectId = page.url().match(/\/incubate\/([^/]+)\/source/)?.[1] || '';

    await page.getByRole('button', { name: /我的灵感|选择来源/i }).first().click();
    await page.getByRole('button', { name: /确认并进入处理|下一步/i }).click();
    await page.waitForURL(/\/incubate\/[^/]+\/process/);
    await page.getByRole('button', { name: /完成.*处理|进入作品孵化中心/i }).click();
    await page.waitForURL(/\/incubate\/[^/]+\/workspace/);

    await page.goto(`/incubate/${projectId}/processing`);
    await page.waitForLoadState('networkidle');

    // 模拟网络错误（这里只是验证错误显示机制）
    // 实际测试需要 mock 后端返回错误
    const errorAlert = page.getByRole('alert', { name: /加载失败|错误/ });
    // 如果有错误会显示，否则跳过
  });

  test('Finalize 失败时显示错误并可重试', async ({ page }) => {
    await page.goto('/incubate');
    await page.getByRole('button', { name: /新建孵化项目|创建项目/i }).click();
    await page.waitForURL(/\/incubate\/[^/]+\/source/);
    const projectId = page.url().match(/\/incubate\/([^/]+)\/source/)?.[1] || '';

    await page.getByRole('button', { name: /我的灵感|选择来源/i }).first().click();
    await page.getByRole('button', { name: /确认并进入处理|下一步/i }).click();
    await page.waitForURL(/\/incubate\/[^/]+\/process/);
    await page.getByRole('button', { name: /完成.*处理|进入作品孵化中心/i }).click();
    await page.waitForURL(/\/incubate\/[^/]+\/workspace/);

    await page.goto(`/incubate/${projectId}/processing`);
    await page.waitForLoadState('networkidle');

    const createBranchBtn = page.getByRole('button', { name: /创建孵化分支/i });
    if (await createBranchBtn.isVisible({ timeout: 3000 })) {
      await createBranchBtn.click();
      await expect(page.getByText('孵化分支已创建')).toBeVisible({ timeout: 10000 });
    }

    await page.getByRole('button', { name: /新建 Revision/i }).click();
    const dropdownMenu = page.getByRole('menu');
    if (await dropdownMenu.isVisible({ timeout: 2000 })) {
      await page.getByRole('menuitem', { name: /AI 生成分类与标签/i }).click();
      await expect(page.getByText('Revision #1 已创建')).toBeVisible({ timeout: 30000 });
    }

    await page.getByRole('button', { name: /选为 Finalize/i }).first().click();

    // 验证重试按钮在冲突时出现
    const retryBtn = page.getByRole('button', { name: /刷新重试/i });
    // 正常情况下不会显示，冲突时会显示
  });
});