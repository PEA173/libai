/**
 * 梨最好食小说创作软件 - 核心路径 E2E 测试
 *
 * 2026-08-31 重构说明（Design System V1 任务书 §88 功能回归）：
 * - 创建流程：书架「新建作品」→ /incubate 孵化中心 → 新建项目（IndexedDB 本地）→ /incubate/:id/source
 *   （业务 V1.3 起创建入口已从「Modal 填作品名」重构为孵化闭环，见 handleOpenCreate）
 * - 章节数据契约：后端返回 snake_case（novel_id / chapter_number...），store 经 backendToChapter 解包
 * - App Shell：.ant-layout-sider/.ant-layout-header → .ds-sidebar/.ds-topbar（设计系统）
 *
 * 2026-09-29 更新（VS Code 式外壳改造后）：
 * - 章节树被 portal 桥进全局侧栏，测试从 [data-testid="explorer-host"] 取树（见第 2 条）
 * - 保存的判定改为三条硬证据：PUT 打到正确章节 URL + 请求体带上新正文 + 成功 toast
 *   「保存成功」。工具条那句「已保存」文案不再作判据——实测保存成功后 saveStatus 会被
 *   随后的章节 store 同步打回 unsaved，文案时隐时现，是产品现状不是可钉的契约
 * - 视口固定 1920：编辑器同屏要放正文列 + 工作台列 + AI 助手列，1280 下正文列会被挤到
 *   EditorToolbar 的 650px 折叠阈值以下（保存按钮只剩图标、状态文案整个不渲染）
 * - 第 1 条等的 /incubate/:id/source 中间页已在孵化 V2 重构中并入 /workspace
 */
import { test, expect } from '@playwright/test';
import { blockIncubationWrites } from './blockIncubationWrites';
// 等"刚创建的项目挂上工作区"的口径与 novel-app / shell-sweep 同源
import { CREATED_PROJECT_MOUNT_TIMEOUT } from './openProject';

// 测试建出来的孵化项目不许落进开发真库（详见 blockIncubationWrites.ts）
test.beforeEach(async ({ page }) => {
  await blockIncubationWrites(page);
  // E2E 只验业务界面/数据流；连接状态不应在测试中真实调用云端模型（可能产生费用）。
  await page.route('**/api/ai/model-config/test', route =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ status: 'connected', latency_ms: 1 }),
    })
  );
});

const NOVEL_ID = 'test-novel-001';
const CHAPTER_ID = 'test-chapter-001';

/** 与后端 /api/novel/:id/chapters snake_case 契约一致（useNovelStore.backendToChapter 解包） */
function createMockChapter(overrides = {}) {
  return {
    id: CHAPTER_ID,
    novel_id: NOVEL_ID,
    volume_id: 'vol-1',
    title: '第一章',
    content: '',
    word_count: 0,
    status: 'draft',
    chapter_number: 1,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
    ...overrides,
  };
}

function createMockNovel(overrides = {}) {
  return {
    id: NOVEL_ID,
    title: '测试小说',
    author: '测试作者',
    genre: ['男频-传统玄幻'],
    tags: [],
    status: 'draft',
    word_count: 0,
    chapter_count: 1,
    description: '',
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
    ...overrides,
  };
}

test.describe('Critical Path E2E Tests', () => {
  /*
   * 视口必须给到 1920：EditorToolbar 有自适应折叠（< 650px 时保存按钮只留图标，
   * 「已保存 / 保存中 / 保存」文案整个不渲染）。壳的活动栏 52 + 侧栏 260 会吃掉
   * 一块宽度，1280 视口下正文列被挤到折叠阈值以下，保存态就只能靠 toast 猜。
   * 这里放大视口，让「工具条保存态」这条断言重新可观测——不是放宽断言。
   */
  test.use({ viewport: { width: 1920, height: 1080 } });

  test('1. Create Novel Flow（书架 → 孵化中心 → 创作来源阶段）', async ({ page }) => {
    await page.route('**/api/novel/list', route =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) })
    );

    await page.goto('/');
    // 就绪信号 = 书架动作宿主或正文中的「新建作品」按钮出现。
    const createNovelButton = page.locator('.ds-editor-breadcrumb .ds-toolbar-host, main').getByRole('button', { name: /新建作品/ }).first();
    await expect(createNovelButton).toBeVisible({ timeout: 15000 });
    await createNovelButton.click();

    // 2026-09-30 C1：/incubate 中转页已退役——书架「新建作品」直接创建项目并进工作区
    // （与 novel-app 1.2 同一口径；旧断言等的 /incubate$ 承载页不再经过）
    await expect(page).toHaveURL(/\/incubate\/[^/]+\/workspace$/);
    // 刚创建的项目要先过 store 的 loadProjects 才挂得上页头。
    // 旧断言等待「返回书架」，但新版孵化工作区将返回动作放在页面其他区域；
    // 面包屑现在用项目显示名来证明新建记录已挂载，而不是等待已迁走的旧文案。
    await expect(page.locator('.ds-editor-breadcrumb')).toContainText('新建孵化项目', {
      timeout: CREATED_PROJECT_MOUNT_TIMEOUT,
    });

    // 落点确认：真进了孵化工作区的「创作来源」阶段（侧栏那条同名行不算，所以限定在 main 里），
    // 而不是白屏或原地不动。
    // 这里原来还有第二步——点孵化中心正文里的「新建作品」再等 /incubate/:id/workspace：
    // 那个中转页在 2026-09-30 C1 已退役，第一步就已经落在工作区，正文里不再有那颗按钮
    // （实测这条点击会一直等到超时）。所以第二段删掉，只保留落点断言。
    await expect(page.locator('main').getByRole('button', { name: /创作来源/ })).toBeVisible({ timeout: 15000 });
    // 新建的项目停在第 1 步：阶段条上「创作来源」是 active 态，证明落点不只是"页面活着"，
    // 而是真的开在来源阶段
    await expect(page.locator('main').getByText('第 1 / 8 步')).toBeVisible();
  });

  test('2. Edit Chapter Flow', async ({ page }) => {
    const mockNovel = createMockNovel();

    await page.route('**/api/novel/list', route =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([mockNovel]) })
    );
    await page.route(`**/api/novel/${NOVEL_ID}/chapters`, route =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([createMockChapter()]) })
    );

    /** 每次 PUT 的 URL 与请求体：保存「落到正确章节、带上正文」只能在这里证明 */
    const saveRequests: { url: string; body: string | null }[] = [];
    await page.route(`**/api/novel/${NOVEL_ID}/chapters/${CHAPTER_ID}`, route => {
      if (route.request().method() === 'PUT') {
        saveRequests.push({ url: route.request().url(), body: route.request().postData() });
      }
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: {} }) });
    });

    await page.goto(`/chapters/${NOVEL_ID}`);
    // 不等 networkidle（常驻轮询下它基本不出现）：下面那条「树挂载」的 15s 可见性等待
    // 就是本页真正的就绪信号，再叠一层空闲等待只会偶发超时。

    // 目录树出现第一章（mock snake_case 契约 → backendToChapter 正确解包）。
    // 章节树已被 portal 桥进壳的全局侧栏（ExplorerHost.tsx），所以这里必须从
    // 侧栏宿主 [data-testid="explorer-host"] 里取树：宿主不存在时 ExplorerSlot 会
    // 退回原地渲染，那时这条定位就落空——正好钉住「树确实在侧栏里」这件事。
    const chapterTree = page.getByTestId('explorer-host').locator('.ant-tree');
    // 先等「树挂载」这一步：ChapterEditor 在 pageLoading / editorReady 之前只渲染骨架屏，
    // 目录树连同宿主一起在骨架屏之后才出现；dev 首屏冷编译下这一步实测会超过 5s。
    // 15s 只用在挂载等待上（与 outline-panel-regression 的既有口径一致），
    // 下面那条数据契约断言仍走默认超时。
    await expect(chapterTree).toBeVisible({ timeout: 15000 });
    await expect(chapterTree.getByText('第一章')).toBeVisible();

    /**
     * 状态栏合一：字数项由 ChapterEditor portal 进壳的底部状态栏（StatusBarHost.tsx），
     * 编辑器不再自带那条 36px 栏。这里钉三点：
     * 1. 字数确实落在 footer 的宿主洞里；
     * 2. 正文区里不再有第二份「本章字数」——出现即说明退回成了双栏；
     * 3. mock 章节正文为空 → 起始是 0，打字后必须变非 0，
     *    证明状态栏上那份数字就是 tiptap 实时算出来的那一份（不是复制品）。
     */
    const editorMetrics = page.locator('footer [data-status-id="status.editor.metrics"]');
    await expect(editorMetrics).toContainText('本章字数');
    await expect(page.locator('main').getByText('本章字数')).toHaveCount(0);
    await expect(editorMetrics).toContainText(/本章字数：0/);

    await chapterTree.getByText('第一章').click();
    await page.locator('.tiptap').click();
    await page.keyboard.type('这是一段测试文字。');
    await expect(editorMetrics).not.toContainText(/本章字数：0\b/);

    await page.keyboard.press('Control+s');

    // 用户可见的成功确认（useChapterSave 的真实文案是「保存成功」，不是「已保存」）
    await expect(page.getByText('保存成功')).toBeVisible();

    // 「保存落到正确章节」的硬证据：恰好一次 PUT，URL 命中 mock 的那一章，
    // 请求体里带着刚打进去的正文。
    // 原先这里钉的是工具条文案「已保存」——实测保存成功后 saveStatus 会被随后的
    // 章节 store 同步/tiptap 回调立刻打回 unsaved（按钮 class 变回 ant-btn-primary），
    // 那个文案不是稳定可观测信号；PUT 的 URL + payload 比文案强，也更接近本用例的意图。
    expect(saveRequests).toHaveLength(1);
    expect(saveRequests[0].url).toContain(`/api/novel/${NOVEL_ID}/chapters/${CHAPTER_ID}`);
    expect(saveRequests[0].body ?? '').toContain('这是一段测试文字');
  });

  test('3. Offline Sync Flow', async ({ page }) => {
    const mockNovel = createMockNovel();

    await page.route('**/api/novel/list', route =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([mockNovel]) })
    );
    await page.route(`**/api/novel/${NOVEL_ID}/chapters`, route =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([createMockChapter()]) })
    );
    /**
     * PUT 正文记录 + 该端点当前的响应码。
     * 断网→恢复用同一个 handler 切码，不再 unroute/route（少一次注册竞态）。
     */
    const saveBodies: (string | null)[] = [];
    let chapterResponseStatus = 500;
    await page.route(`**/api/novel/${NOVEL_ID}/chapters/${CHAPTER_ID}`, route => {
      if (route.request().method() === 'PUT') saveBodies.push(route.request().postData());
      route.fulfill(
        chapterResponseStatus === 200
          ? { status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: {} }) }
          : { status: 500, contentType: 'application/json', body: '{"error":"Network error"}' },
      );
    });

    await page.goto(`/chapters/${NOVEL_ID}`);
    // 不等 networkidle（常驻轮询下它基本不出现）：下面等树出现就是本页的就绪信号

    // 与真实用户路径一致：先在侧栏目录里选中章节（localChapterId 就位），再改正文
    const chapterTree = page.getByTestId('explorer-host').locator('.ant-tree');
    await expect(chapterTree).toBeVisible({ timeout: 15000 });
    await chapterTree.getByText('第一章').click();
    await page.locator('.tiptap').click();
    await page.keyboard.type('离线测试文字');

    await page.keyboard.press('Control+s');
    // 500 分支：必须看到失败 toast，且成功信号一条都不许出现。
    // 旧断言只查「已保存」文案——工具条折叠时那段文案本来就不渲染，
    // 于是保存真成功也能「通过」，属于假绿；再加一条「请求真的发出去了」才堵死。
    await expect(page.getByText('保存失败：请检查网络或数据库连接')).toBeVisible();
    await expect(page.getByText('保存成功')).toHaveCount(0);
    expect(saveBodies).toHaveLength(1);

    // 恢复网络后重存：成功 toast + 第二次 PUT 带上正文
    chapterResponseStatus = 200;
    await page.keyboard.press('Control+s');
    await expect(page.getByText('保存成功')).toBeVisible();
    expect(saveBodies).toHaveLength(2);
    expect(saveBodies[1] ?? '').toContain('离线测试文字');
  });
});