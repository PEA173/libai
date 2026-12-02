/**
 * 大纲管理面板回退回归 E2E（P0 UI/Route Regression）
 *
 * 当前形态（2026-09-29 按真实入口重写）：大纲的**唯一入口**是
 *   编辑器工具条「打开AI成文工作台」→ 工作台区域页签「大纲管理」
 * 点击后是「固定到工作台」形态（docked）；再点工作台头部的图钉按钮解除固定，
 * 才回到悬浮面板（data-testid="outline-float-panel"）。
 *
 * 旧版这条用例为什么是死的（改造前就已失效，非本次外壳改造造成）：
 * 1. `getByRole('button', { name: '目录' })` 根本不存在——SidebarDirectory 的「目录」
 *    早已从可点按钮改成纯标题 div（见 SidebarDirectory.tsx:283 注释
 *    「仅作标题，不再打开大纲面板」），点它打不开任何面板。
 * 2. `panel.getByRole('button', { name: /移到正文右侧/ })` 也不在悬浮面板里——
 *    左右切换的老控件已随 dock 化删除（OutlineManagementPanel.tsx:461 注释），
 *    现在这个按钮只属于**工作台头部**，且它切的是 docked 面板在正文左/右的位置，
 *    默认 dockedSide='right' 时按钮文案是「移到正文左侧」。
 * 3. `G-008 情节细化` 只剩代码注释与成功 toast 文案，界面上不再渲染该标记。
 *
 * 仍然成立的守卫点（本文件现在钉的东西）：
 * - 旧挂载形态（左侧 antd Drawer + 「大纲管理」标题）不得复活
 * - 四 Tab（大纲/世界观/人设/物品）与 formal:* 正式节点行必须渲染
 * - 悬浮面板按比例取宽（不是定宽 400px），可拖拽、可解除固定
 */
import { test, expect } from '@playwright/test';
import { blockIncubationWrites } from './blockIncubationWrites';

// 编辑器页也会触发孵化 store 的轮询双写，统一不让它落进开发真库
test.beforeEach(async ({ page }) => {
  await blockIncubationWrites(page);
});

const NOVEL_ID = 'e2e-outline-novel';
const CHAPTER_ID = 'e2e-outline-ch1';

function mockNovel() {
  return {
    id: NOVEL_ID,
    title: '回归测试小说',
    author: '测试作者',
    genre: ['男频-传统玄幻'],
    tags: [],
    status: 'draft',
    word_count: 0,
    chapter_count: 1,
    description: '',
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  };
}

function mockChapter() {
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
  };
}

/** 含 formal:* 正式节点的 mock 大纲（后端 FormalOutlineService 落库形状） */
function mockOutlines() {
  return {
    code: 0,
    message: 'success',
    data: [
      { id: 101, novel_id: NOVEL_ID, title: '作品定位-商业定位', content: '末世求生+系统流', chapter_range: 'formal:positioning', sort_order: 10 },
      { id: 102, novel_id: NOVEL_ID, title: '故事结构-核心冲突', content: '联邦 vs 荒兽', chapter_range: 'formal:conflict', sort_order: 20 },
      { id: 103, novel_id: NOVEL_ID, title: '第一卷-第1章梗概', content: '苏醒绑定系统', chapter_range: 'formal:ch1', sort_order: 32 },
    ],
    total: 3,
  };
}

async function mockEditorAPIs(page: any, outlines: any) {
  await page.route('**/api/novel/list', (route: any) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([mockNovel()]) }),
  );
  await page.route(`**/api/novel/${NOVEL_ID}/chapters`, (route: any) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([mockChapter()]) }),
  );
  await page.route(`**/api/novel/${NOVEL_ID}/chapters/${CHAPTER_ID}`, (route: any) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: {} }) }),
  );
  await page.route('**/api/creative/outlines/list*', (route: any) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(outlines) }),
  );
  await page.route('**/api/characters*', (route: any) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: [] }) }),
  );
  await page.route('**/api/creative/world/list*', (route: any) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: [] }) }),
  );
  await page.route('**/api/creative/items/list*', (route: any) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: [] }) }),
  );
}

/**
 * 大纲的唯一真实入口：编辑器工具条「打开AI成文工作台」（EditorToolbar 的 aria-label）
 * → 工作台区域页签「大纲管理」（antd Segmented 的 label）。
 * 点页签会把大纲**固定**到工作台位置（docked），这是产品默认落点。
 */
async function openDockedOutline(page: any) {
  await page.goto(`/chapters/${NOVEL_ID}`);
  // 不等 networkidle：本应用常驻轮询 /api/health/vram-status 与 /api/incubate/sync/version，
  // 空闲态基本不出现，等它就是给自己造偶发超时——这个文件的 5 条用例此前全部卡在
  // `page.waitForLoadState: Test timeout exceeded` 上（不是大纲面板真的坏了）。
  // 就绪信号改成下一步真正要点的那颗按钮。
  await expect(page.getByRole('button', { name: '打开AI成文工作台' })).toBeVisible({ timeout: 15000 });

  await page.getByRole('button', { name: '打开AI成文工作台' }).click();
  await page.locator('.ant-segmented-item-label', { hasText: '大纲管理' }).click();

  const dockTitle = page.getByText('大纲管理 · 已固定到 AI 成文工作台');
  await expect(dockTitle).toBeVisible({ timeout: 15000 });
  return dockTitle;
}

/**
 * docked → 悬浮：点工作台头部的图钉按钮解除固定。
 * 该按钮只有 PushpinOutlined 图标、没有文字也没有 aria-label，拿不到可访问名，
 * 所以用图标类名定位；固定态下面板自己的「固定到工作台」按钮不渲染（docked 短路），
 * 因此 .anticon-pushpin 在页面上是唯一的，先断言唯一再点，避免点到错的那个。
 */
async function openOutlinePanel(page: any) {
  await openDockedOutline(page);

  const undockButton = page.locator('button:has(.anticon-pushpin)');
  await expect(undockButton).toHaveCount(1);
  await undockButton.click();

  const panel = page.getByTestId('outline-float-panel');
  await expect(panel).toBeVisible({ timeout: 15000 });
  return panel;
}

test.describe('大纲管理面板回退回归', () => {
  // 大纲固定态与正文、AI 助手面板三列并排，1280 宽会把正文挤到没有可测几何，
  // 这里给足宽度让「面板在正文左/右」这类断言成立
  test.use({ viewport: { width: 1600, height: 900 } });

  test('旧 Drawer 形态不得出现', async ({ page }) => {
    await mockEditorAPIs(page, mockOutlines());
    await openDockedOutline(page);
    // 整个页面不得出现"大纲管理"标题的 antd Drawer（旧挂载形态）
    await expect(page.locator('.ant-drawer').filter({ hasText: '大纲管理' })).toHaveCount(0);
    // 悬浮面板此时不应存在：docked 与 float 互斥，两者同时出现就是挂载逻辑回退了
    await expect(page.getByTestId('outline-float-panel')).toHaveCount(0);
  });

  test('悬浮面板渲染新版四 Tab（含 formal 正式节点行）', async ({ page }) => {
    await mockEditorAPIs(page, mockOutlines());
    const panel = await openOutlinePanel(page);

    await expect(panel.getByRole('tab', { name: /大纲/ })).toBeVisible();
    await expect(panel.getByRole('tab', { name: /世界观/ })).toBeVisible();
    await expect(panel.getByRole('tab', { name: /人设/ })).toBeVisible();
    await expect(panel.getByRole('tab', { name: /物品/ })).toBeVisible();
    // 悬浮态自己的动作是「固定回工作台」。旧的 G-008 标记已不成渲染产物（只剩代码注释
    // 与成功 toast），面板内的左右切换控件也已随 dock 化删除，改钉这个按钮。
    await expect(panel.getByRole('button', { name: '固定到工作台' })).toBeVisible();
    // formal:* 正式节点真实渲染（Creation Pipeline 物化数据链路）
    await expect(panel.getByText('作品定位-商业定位')).toBeVisible();
    await expect(panel.getByText('第一卷-第1章梗概')).toBeVisible();
    // 比例填充：面板宽度 ≈ 定位父级（编辑器区）的 30%，定宽 400px 在宽屏下显窄即本次回归。
    // 分母不能用视口：壳的活动栏 + 侧栏已经从视口里吃掉一块，
    // 拿视口当分母会把「相对编辑器区 30%」误读成回归。
    const box = await panel.boundingBox();
    const hostWidth = await panel.evaluate(
      (el: HTMLElement) => (el.offsetParent as HTMLElement | null)?.clientWidth ?? window.innerWidth,
    );
    const ratio = (box?.width ?? 0) / hostWidth;
    expect(ratio).toBeGreaterThan(0.27);
    expect(ratio).toBeLessThan(0.34);
    await panel.screenshot({ path: 'e2e/outline-panel-new.png' });
  });

  test('位置切换：固定态能在正文左/右之间往返', async ({ page }) => {
    await mockEditorAPIs(page, mockOutlines());
    await openDockedOutline(page);

    // 左右切换按钮只存在于**工作台头部**（悬浮面板里没有这个控件），
    // 它切的是 dockedSide；默认 right，所以初始文案是「移到正文左侧」。
    const moveButton = page.getByRole('button', { name: /移到正文(左侧|右侧)/ });
    await expect(moveButton).toHaveText('移到正文左侧');

    // 限定在 main 里：d8ab936 给壳的侧栏头部加了「作品/孵化项目」分段切换，
    // 全站查 `.ant-segmented` 会同时命中它（strict mode violation），
    // 而这里要量的是编辑器自己的那一排标签。
    const tabRow = page.locator('main .ant-segmented');
    const prose = page.locator('.tiptap');
    await expect(tabRow).toBeVisible();
    await expect(prose).toBeVisible();
    // 固定于右侧：工作台（含大纲面板）整体在正文右边
    expect((await tabRow.boundingBox())!.x).toBeGreaterThan((await prose.boundingBox())!.x);

    await moveButton.click();
    await expect(page.getByRole('button', { name: '移到正文右侧' })).toBeVisible();
    // 文案翻转之外还得看几何：面板真的换到正文左边，而不是只改了个字符串
    expect((await tabRow.boundingBox())!.x).toBeLessThan((await prose.boundingBox())!.x);
  });

  test('拖拽顶部栏可自由移动面板位置', async ({ page }) => {
    await mockEditorAPIs(page, mockOutlines());
    const panel = await openOutlinePanel(page);

    const before = await panel.boundingBox();
    const handle = panel.locator('[data-drag-handle]');
    const hb = await handle.boundingBox();
    // 落点选在左侧提示文字区，避开右侧按钮（按钮上不启动拖拽）
    const sx = hb!.x + 50;
    const sy = hb!.y + hb!.height / 2;
    await page.mouse.move(sx, sy);
    await page.mouse.down();
    await page.mouse.move(sx + 200, sy + 120, { steps: 12 });
    await page.mouse.up();
    const after = await panel.boundingBox();
    expect(after!.x - before!.x).toBeGreaterThan(150);
    expect(after!.y - before!.y).toBeGreaterThan(80);
    // 拖拽后面板仍可用：Tab 与关闭按钮正常
    await expect(panel.getByRole('tab', { name: /大纲/ })).toBeVisible();
  });

  test('空数据时仍是新版结构（用户截图场景复现）', async ({ page }) => {
    await mockEditorAPIs(page, { code: 0, message: 'success', data: [], total: 0 });
    const panel = await openOutlinePanel(page);

    await expect(panel.getByText('暂无大纲')).toBeVisible();
    await expect(panel.getByRole('tab', { name: /大纲/ })).toBeVisible();
    await expect(panel.getByRole('tab', { name: /世界观/ })).toBeVisible();
    await expect(panel.getByRole('tab', { name: /人设/ })).toBeVisible();
    await expect(panel.getByRole('tab', { name: /物品/ })).toBeVisible();
    await panel.screenshot({ path: 'e2e/outline-panel-new-empty.png' });
  });
});
