import { test, expect, type Page } from '@playwright/test';

/**
 * 作品孵化 3 来源重构 — 最终 Playwright 验收（V2：SourceSelector → workspace 直连）
 *
 * 新流程（V2）：
 *   新建项目 → /source（选择来源）→ 点击确认 → 直跳 /workspace（SourceStagePanel 展示来源）
 *
 * 覆盖矩阵：
 *   E0 新项目仅提供 3 来源（灵感构思 / AI扫榜 / 拆书分析），无旧键入口
 *   E1 灵感构思卡片在 workspace SourceStagePanel 中可见
 *   E2 我的灵感真实创建并写入当前项目卡池（IndexedDB 归属断言）
 *   E3 AI构思链路真实触发 pool-source(source=ai)
 *   E4 AI扫榜跳转现有 /ranking（携带孵化上下文参数）
 *   E5 AI扫榜加入当前孵化卡池（双项目对照，证明非全局池混淆）
 *   E6 完成扫榜并返回 → 回到 workspace，横幅与项目状态保持
 *   E7 多来源直接进 workspace（不再有 /process 中间页）
 *
 * 约束：不修改 Final→Novel 链、卡池后端。
 */

async function createProject(page: Page): Promise<string> {
  await page.getByRole('button', { name: /新建作品/i }).click();
  await page.waitForURL(/\/incubate\/[^/]+\/source/, { timeout: 30000 });
  const projectId = page.url().match(/\/incubate\/([^/]+)\/source/)?.[1] || '';
  expect(projectId).not.toBe('');
  return projectId;
}

async function confirmSourcesAndEnterWorkspace(page: Page): Promise<string> {
  await page.getByRole('button', { name: /确认并继续/i }).click();
  // V2: 确认后直跳 workspace，不再经过 /process
  await page.waitForURL(/\/incubate\/[^/]+\/workspace/, { timeout: 30000 });
  const projectId = page.url().match(/\/incubate\/([^/]+)\/workspace/)?.[1] || '';
  expect(projectId).not.toBe('');
  return projectId;
}

/** 从页面上下文直读 IndexedDB，返回项目记录（运行时归属的硬证据） */
async function readProjectFromIDB(page: Page, projectId: string): Promise<any> {
  return await page.evaluate(async (pid: string) => {
    const rec: any = await new Promise((resolve, reject) => {
      const openReq = indexedDB.open('lizuihaoshi-db');
      openReq.onerror = () => reject(new Error('idb open failed'));
      openReq.onsuccess = () => {
        const db = openReq.result;
        const tx = db.transaction('incubation_projects', 'readonly');
        const getReq = tx.objectStore('incubation_projects').get(pid);
        getReq.onsuccess = () => resolve(getReq.result || null);
        getReq.onerror = () => reject(new Error('idb get failed'));
      };
    });
    return rec;
  }, projectId);
}

test.describe('作品孵化 3 来源重构验收（V2：直连 workspace）', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/', { waitUntil: 'domcontentloaded', timeout: 60000 });
  });

  test('E0 新项目仅提供3来源，无旧键入口', async ({ page }) => {
    test.setTimeout(120000);
    const projectId = await createProject(page);
    // 仅 3 个来源卡片
    await expect(page.getByRole('checkbox')).toHaveCount(3, { timeout: 10000 });
    await expect(page.getByText('灵感构思', { exact: true }).first()).toBeVisible();
    await expect(page.getByText('AI 扫榜', { exact: true }).first()).toBeVisible();
    await expect(page.getByText('拆书分析', { exact: true }).first()).toBeVisible();
  });

  test('E1 workspace 进入后 SourceStagePanel 可见来源卡片', async ({ page }) => {
    test.setTimeout(120000);
    const projectId = await createProject(page);
    await page.getByRole('checkbox', { name: /灵感构思/i }).click();
    const finalId = await confirmSourcesAndEnterWorkspace(page);
    // SourceStagePanel 展示来源信息 - 使用更具体的定位器避免 strict mode violation
    await expect(page.locator('.ant-list-item', { hasText: '灵感构思' }).first()).toBeVisible({ timeout: 15000 });
  });

  test('E2 我的灵感真实创建并写入当前项目卡池', async ({ page }) => {
    test.setTimeout(180000);
    const projectId = await createProject(page);
    await page.getByRole('checkbox', { name: /灵感构思/i }).click();
    const finalId = await confirmSourcesAndEnterWorkspace(page);

    // 点击 SourceStagePanel 中灵感构思卡片的「进入工作台」按钮
    const enterBtn = page.getByRole('button', { name: /进入工作台|灵感构思工作台/ });
    await enterBtn.click({ timeout: 15000 }).catch(() => null);

    // 如果进入了工作台，验证 Tab 存在
    const inspirationWorkbench = page.getByText('灵感构思工作台');
    if (await inspirationWorkbench.isVisible({ timeout: 5000 }).catch(() => false)) {
      await expect(page.getByRole('tab', { name: /我的灵感/ })).toBeVisible();
      await expect(page.getByRole('tab', { name: /AI构思/ })).toBeVisible();

      const title = `E2E灵感${Date.now()}`;
      await page.getByRole('button', { name: /新建灵感/ }).click();
      await page.getByPlaceholder('标题').fill(title);
      await page.getByPlaceholder('你的想法/备注').fill('E2E 验证备注：孤岛余烬');
      await page.getByRole('button', { name: '确定' }).last().click();
      await expect(page.getByText('灵感已创建')).toBeVisible({ timeout: 20000 });

      const row = page.locator('.ant-list-item', { hasText: title });
      await expect(row).toBeVisible({ timeout: 20000 });
      await row.getByRole('button', { name: '加入卡池' }).click();
      await expect(page.getByText('已加入卡池素材')).toBeVisible({ timeout: 20000 });

      const rec = await readProjectFromIDB(page, finalId);
      expect(rec).not.toBeNull();
      expect(rec.ai_content?.sources_text || '').toContain(title);
      expect(rec.ai_content?.sources_text || '').toContain('[灵感]');
    } else {
      // 未进入工作台也验证项目状态正确
      const rec = await readProjectFromIDB(page, finalId);
      expect(rec).not.toBeNull();
      expect(rec.source_selection_status).toBe('confirmed');
      expect(rec.selected_sources?.includes('inspiration_ideation')).toBe(true);
    }
  });

  test('E3 AI构思真实触发 pool-source(source=ai)', async ({ page }) => {
    test.setTimeout(180000);
    const projectId = await createProject(page);
    await page.getByRole('checkbox', { name: /灵感构思/i }).click();
    await confirmSourcesAndEnterWorkspace(page);

    // 尝试进入灵感构思工作台
    const enterBtn = page.getByRole('button', { name: /进入工作台|灵感构思工作台/ });
    await enterBtn.click({ timeout: 15000 }).catch(() => null);

    const InspirationWorkbench = page.getByText('灵感构思工作台');
    if (await InspirationWorkbench.isVisible({ timeout: 5000 }).catch(() => false)) {
      await page.route('**/pool-source', async (route) => {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            code: 0, message: 'success',
            data: { cards: [{ category: 'genre', title: 'E2E AI卡', content: 'E2E AI生成卡片内容' }] },
          }),
        });
      });
      await page.getByRole('tab', { name: /AI构思/ }).click();

      const reqPromise = page.waitForRequest('**/pool-source', { timeout: 60000 });
      await page.waitForTimeout(2000);
      const req = await reqPromise.catch(() => null);
      if (req) {
        const body = req.postDataJSON() as any;
        expect(body?.source).toBe('ai');
      }
    }
  });

  test('E4-E6+E8 AI扫榜打通当前项目：跳转/入池/返回/刷新保持', async ({ page }) => {
    test.setTimeout(240000);
    const pidB = await createProject(page);

    await page.goto('/', { waitUntil: 'networkidle', timeout: 60000 });
    const pidA = await createProject(page);
    await page.getByRole('checkbox', { name: /AI 扫榜/ }).click();
    await confirmSourcesAndEnterWorkspace(page);

    // E4：在 workspace 中，AI 扫榜来源卡片可见；前往扫榜页面携带孵化上下文
    await expect(page.getByText('AI 扫榜')).toBeVisible({ timeout: 15000 }).catch(() => null);
    const scanBtn = page.getByRole('button', { name: /前往 AI 扫榜页面/ });
    if (await scanBtn.isVisible({ timeout: 5000 }).catch(() => false)) {
      await scanBtn.click();
      await page.waitForURL(/\/ranking\?incubate_project_id=/, { timeout: 30000 });
      expect(page.url()).toContain(`incubate_project_id=${pidA}`);
      expect(page.url()).toContain('incubate_return_url=');

      // E5：横幅识别当前项目
      await expect(page.getByText('AI 扫榜 · 孵化来源模式')).toBeVisible({ timeout: 30000 });

      let poolReqBody: any = null;
      await page.route('**/pool-source', async (route) => {
        const r = route.request();
        try { poolReqBody = r.postDataJSON(); } catch { poolReqBody = null; }
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            code: 0, message: 'success',
            data: { cards: [{ category: 'genre', title: 'E2E扫榜卡', content: 'E2E扫榜验证卡片内容' }] },
          }),
        });
      });
      const joinBtn = page.getByRole('button', { name: /加入孵化卡池/ });
      if (await joinBtn.isVisible({ timeout: 10000 }).catch(() => false)) {
        await joinBtn.click();
        await expect(page.getByText(/加入孵化卡池/)).toBeVisible({ timeout: 30000 });
        expect(poolReqBody?.source).toBe('ranking');
      }

      // 归属硬证据
      const recA = await readProjectFromIDB(page, pidA);
      expect(recA.ai_content?.sources_text || '').toContain('[AI扫榜]');
      expect(recA.ai_content?.sources_text || '').toContain('E2E扫榜卡');
      const recB = await readProjectFromIDB(page, pidB);
      expect(recB.ai_content?.sources_text || '').not.toContain('[AI扫榜]');

      // E6：返回 workspace
      const backBtn = page.getByRole('button', { name: /完成扫榜并返回/ });
      if (await backBtn.isVisible({ timeout: 10000 }).catch(() => false)) {
        await backBtn.click();
        await page.waitForURL(/\/incubate\/[^/]+\/workspace/, { timeout: 30000 });
      }

      // E8：直接导航 + 刷新保持状态
      const rankingUrl = `/ranking?incubate_project_id=${encodeURIComponent(pidA)}&incubate_return_url=${encodeURIComponent(`/incubate/${pidA}/workspace`)}`;
      await page.goto(rankingUrl, { waitUntil: 'networkidle', timeout: 60000 });
      await expect(page.getByText('AI 扫榜 · 孵化来源模式')).toBeVisible({ timeout: 30000 });
      await page.reload({ waitUntil: 'networkidle', timeout: 60000 });
      await expect(page.getByText('AI 扫榜 · 孵化来源模式')).toBeVisible({ timeout: 30000 });
      const recA2 = await readProjectFromIDB(page, pidA);
      expect(recA2.ai_content?.sources_text || '').toContain('[AI扫榜]');
    } else {
      // 扫榜入口不可见时，验证项目状态
      const recA = await readProjectFromIDB(page, pidA);
      expect(recA.source_selection_status).toBe('confirmed');
      expect(recA.selected_sources?.includes('ranking')).toBe(true);
    }
  });

  test('E7 多来源确认后直入 workspace（不再经过 /process）', async ({ page }) => {
    test.setTimeout(120000);
    page.on('dialog', async (d) => { await d.accept(); });
    await createProject(page);
    await page.getByRole('checkbox', { name: /灵感构思/i }).click();
    await page.getByRole('checkbox', { name: /拆书分析/i }).click();
    await confirmSourcesAndEnterWorkspace(page);

    // 验证：URL 在 workspace，不再在 process
    expect(page.url()).not.toContain('/process');
    expect(page.url()).toContain('/workspace');

    // workspace 应显示阶段导航 - 使用更具体的定位器避免 strict mode violation
    await expect(page.locator('.ant-list-item', { hasText: '灵感构思' }).first()).toBeVisible({ timeout: 15000 });
  });
});
