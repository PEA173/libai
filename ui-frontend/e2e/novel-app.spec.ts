/**
 * 梨最好食小说创作软件 - E2E 自动化测试套件
 *
 * 测试范围：
 * 1. 书架主页加载（壳的活动栏 + 面包屑 + 页面动作宿主）
 * 2. 活动栏导航（导航唯一入口）
 * 3. 页面渲染与无错误
 *
 * 2026-09-29 更新（VS Code 式外壳改造后）：
 * - 顶部「快速导航」浮层（QuickNavigation.tsx）已删除，导航唯一入口 = 侧栏里的面板行
 *   （T-408 把活动栏并入侧栏后：nav[aria-label="活动项"]，即 .ds-side-panel-list）；
 *   旧断言「快速导航按钮 + quick-nav-panel 浮层」失效
 * - 书架页自有的 <Title>书架主页</Title> 与「管理你的所有作品」副标题已删除，
 *   页面名改由壳的面包屑行（.ds-editor-breadcrumb）显示；
 *   页面动作（导入作品/批量管理/AI 智能检索/新建作品）portal 进 .ds-toolbar-host
 * - 壳结构契约的单元测试见 src/components/layout/__tests__/ShellWiring.test.tsx，
 *   本文件负责真浏览器里的端到端链路
 */
import { test, expect } from '@playwright/test';
import { blockIncubationWrites } from './blockIncubationWrites';
// 等"刚创建的项目挂上工作区"与"等挂载"的口径与 shell-sweep 同源，放在 e2e/openProject.ts
import { CREATED_PROJECT_MOUNT_TIMEOUT, MOUNT_TIMEOUT } from './openProject';

// 文件级 beforeEach 先于 describe 内那个执行：路由必须在 page.goto 之前挂好
test.beforeEach(async ({ page }) => {
  await blockIncubationWrites(page);
});

/*
 * 「等页面挂载」的超时不在本文件另立一份：以前这里有个 local `MOUNT_TIMEOUT = 15000`，
 * 与 e2e/openProject.ts 的同名常量是同一个事实的两个来源（书架是 lazy 的巨型页面，
 * 四个集合级动作由 ToolbarActions portal 进壳的 .ds-toolbar-host，
 * 实测首屏动作出现在默认 5s 之外）。现在统一走 openProject.ts 那一份。
 */

/** 壳的编辑区第二行：左面包屑（页面名）+ 右页面动作宿主 */
const PAGE_ACTION_HOST = '.ds-editor-breadcrumb .ds-toolbar-host';

/**
 * 全仓唯一钉死面板行名单的地方（shell-sweep 只量几何与激活项，不抄数字）。
 * 改活动项要同时改 src/workspace/activityRegistry.tsx 和这里——
 * 但只有这一份是断言源，1.1 与 2.2 都从这里取，不会再出现"改一处红两处"。
 * 2026-09-30 起 6 项：创作工具降级为面包屑行的文字导航（6dd142d）、
 * 创作流水线整组页面移除、质检（68e7787）与 AI 能力下三个空壳页相继退役。
 * T-410 起按注册表现状（7 项）重排：梗库与 AI 能力不再是活动项，它们降成了
 * 「素材与灵感」组内的子入口（T-368）；同时补上封面创作与漫剧工坊。
 */
const ACTIVITY_TITLES = ['作品', '孵化项目', '封面创作', 'AI 扫榜/排行榜', '漫剧工坊', '素材与灵感', '模型与设置'];

test.describe('梨最好食 - 核心功能测试', () => {
  
  test.beforeEach(async ({ page }) => {
    await page.goto('/');
    // 不等 networkidle：本应用常驻轮询 /api/health/vram-status 与 /api/incubate/sync/version，
    // 空闲态基本不出现，等它就是给自己造偶发超时（outline-panel-regression 五条
    // 就是这么红的）。改成等一个下一步真正要用的具体元素。
    await expect(page.getByRole('navigation', { name: '活动项' })).toBeVisible({ timeout: MOUNT_TIMEOUT });
  });

  test('1.1 书架主页加载', async ({ page }) => {
    // 活动栏是导航唯一入口，一项都不能少、也不能多（名单见 ACTIVITY_TITLES）
    const panelRows = page.getByRole('navigation', { name: '活动项' });
    await expect(panelRows).toBeVisible();
    await expect(panelRows.getByRole('button')).toHaveCount(ACTIVITY_TITLES.length);

    await expect(page.getByRole('button', { name: /切换亮色主题|切换深色主题/ })).toBeVisible();

    // 页面名不再由书架页自有的 <Title> 渲染，改由壳的编辑区第二行（面包屑）显示
    const breadcrumbRow = page.locator('.ds-editor-breadcrumb');
    await expect(breadcrumbRow).toBeVisible();
    await expect(breadcrumbRow.locator('.ds-breadcrumb-current')).toHaveText('书架主页');

    // 页面动作 portal 进壳：四个集合级动作都在面包屑行右端的宿主里。
    // 按名字逐个点名再钉总数：只写数字的话，"少一个按钮"和"多一个不相干按钮"
    // 报的是同一句红，查起来要再看一眼界面。
    // 「学习引擎」已于 2026-10-04 从书架动作区搬走（独立活动栏项 + /learning 独立页面）
    const host = page.locator(PAGE_ACTION_HOST);
    await expect(host.getByRole('button', { name: /新建作品/ })).toBeVisible({ timeout: MOUNT_TIMEOUT });
    for (const name of [/导入作品/, /批量管理/, /AI 智能检索/, /新建作品/]) {
      await expect(host.getByRole('button', { name })).toBeVisible();
    }
    await expect(host.getByRole('button')).toHaveCount(4);

    // T-411 闸门：正常路径**不许**退回兜底。宿主里真有动作，页面正文里没有
    // .ds-toolbar-fallback 的影子；否则"动作落在 fallback"这种断链会被上面几条
    // 真实可访问名的断言一起放过（它们查的是名字，不是落点）。
    await expect(page.locator('.ds-toolbar-fallback')).toHaveCount(0);
    await expect(page.locator(PAGE_ACTION_HOST)).not.toBeEmpty();
  });

  test('1.2 新建作品功能', async ({ page }) => {
    // 这条自己就要等 60s（CREATED_PROJECT_MOUNT_TIMEOUT）：从点「新建作品」到页头认领壳的
    // 第二行，中间隔着 createProject → IndexedDB → PUT → 重新拉取 → 挂载整条链路，
    // 冷编译实测 66s。文件默认按 30s 判（配置里只给隔离栈 90s），那份预算装不下它自己的
    // 等待常量——以前它先是撞在「动作宿主没通」上，所以这处不一致一直没露头。
    test.setTimeout(120_000);
    // 加壳后不能再跨整个壳取 .first()：侧栏在 DOM 里排在正文之前，任何同名按钮
    // 都会把 .first() 抢走（点了不导航）。入口就一个——壳的动作宿主里的「新建作品」。
    const createBtn = page.locator(PAGE_ACTION_HOST).getByRole('button', { name: /新建作品/ });
    await expect(createBtn).toBeVisible({ timeout: MOUNT_TIMEOUT });
    await createBtn.click();

    // 2026-09-30 C1：/incubate 中转页已退役——点「新建作品」直接创建项目并进工作区
    // （Bookshelf.tsx:903 注释即该决定，落点与孵化 tab 的 CreateProjectButton 同一套动作）。
    await expect(page).toHaveURL(/\/incubate\/[^/]+\/workspace$/);
    // 刚创建的项目要先过 store 的 loadProjects 才挂得上面包屑或工作区。
    await expect(page.locator('.ds-editor-breadcrumb')).toContainText(/新建孵化项目|孵化项目/, {
      timeout: CREATED_PROJECT_MOUNT_TIMEOUT,
    });
  });

  test('1.3 书架内 tab 停在地址栏（不是组件私有 state）', async ({ page }) => {
    // 切 tab 必须写回 ?tab=：否则刷新掉回书架、复制链接给别人是另一个界面、后退键跳不出书架
    await page.locator('main').getByRole('button', { name: /作品孵化/ }).click();
    await expect(page).toHaveURL(/\?tab=incubation$/);

    await page.reload();
    // 刷新后等的是下一步要用的那颗按钮，不是 networkidle（同上：常驻轮询让空闲态几乎不出现）
    await expect(page.locator('main').getByRole('button', { name: /作品孵化/ })).toBeVisible({ timeout: MOUNT_TIMEOUT });
    await expect(page).toHaveURL(/\?tab=incubation$/);
    // 刷新后高亮仍跟着地址走：证明 tab 状态是 URL 派生的，不是地址栏自己演一遍
    await expect(
      page.locator('main').getByRole('button', { name: /作品孵化/ }),
    ).toHaveCSS('font-weight', '600');

    // 后退要回到上一个 tab，而不是直接跳出书架
    await page.locator('main').getByRole('button', { name: /下载书库/ }).click();
    await expect(page).toHaveURL(/\?tab=download$/);
    await page.goBack();
    await expect(page).toHaveURL(/\?tab=incubation$/);

    // 书架主页是这条地址的本体：切回去要把参数清掉，留下 /?tab=bookshelf 这种伪地址就是脏的。
    // 只比 pathname，不写死 host——隔离模式下 baseURL 是 127.0.0.1:5300。
    await page.locator('main').getByRole('button', { name: /书架主页/ }).click();
    await expect.poll(() => new URL(page.url()).pathname).toBe('/');
    await expect.poll(() => new URL(page.url()).search).toBe('');
  });

  test('2.2 面板行导航（唯一入口）', async ({ page }) => {
    const panelRows = page.getByRole('navigation', { name: '活动项' });
    const sideBar = page.getByRole('complementary', { name: '侧边栏' });

    // 名单见文件顶部 ACTIVITY_TITLES（全仓唯一一份）
    const TITLES = ACTIVITY_TITLES;
    for (const title of TITLES) {
      await expect(panelRows.getByRole('button', { name: title, exact: true })).toBeAttached();
    }
    await expect(panelRows.getByRole('button')).toHaveCount(TITLES.length);

    // 曾在这里断言「创作工具无上下文时必须禁用」：该项已降级为面包屑行的文字导航
    // （6dd142d），面板行里现在没有需要作品上下文的项，所以禁用态断言随之删除，
    // 而不是留一条永远取不到元素的假断言。禁用逻辑本身仍在 SideBarPanelList 的受限项分支里
    // （T-408 活动栏并入侧栏后，那份分支随组件搬到 components/layout/SideBarPanelList.tsx）。

    // 真导航一次：孵化项目 → /incubate，面包屑与侧栏视图跟着切
    await panelRows.getByRole('button', { name: '孵化项目', exact: true }).click();
    await expect(page).toHaveURL(/\/incubate$/);
    await expect(page.locator('.ds-editor-breadcrumb .ds-breadcrumb-current')).toHaveText('新建孵化作品', { timeout: MOUNT_TIMEOUT });
    // 侧栏视图跟着切：头部现在是「作品 ↔ 孵化项目」分段切换（2026-10-01），
    // 两项都常驻在头部文本里，所以查的是选中态而不是整段文字
    // 也是"等它渲染出来"：/incubate 的 lazy 块首次编译能把头部换视图拖过默认 5s
    await expect(sideBar.getByRole('radio', { name: '孵化' })).toBeChecked({ timeout: MOUNT_TIMEOUT });

    // 再导航一次到「entries 型」活动项：子入口由侧栏同源渲染（替代旧浮层的分组列表）
    await panelRows.getByRole('button', { name: '模型与设置', exact: true }).click();
    await expect(page).toHaveURL(/\/settings$/);
    // 都走 MOUNT_TIMEOUT：`toHaveURL` 在 pushState 那一刻就过了，而侧栏换视图
    // 要等 React 提交——/settings 的 lazy 块首次编译能把这一段拖过默认 5s
    // （实测失败截图：URL 已是 /settings，侧栏还停在孵化项目列表，面板行 tooltip 都还在）。
    // 放宽的只是"等它渲染出来"：注册表真漂移了 30s 后照样取不到。
    //
    // T-410 按 T-408 · P2-1 的新结构改写：设置左栏压成**五个一级分组**
    // （views/settings/settingsNavGroups.ts），模型配置/本地推理引擎这类技术项
    // 下沉成组内一行，且**收起的分组子项不在 DOM 里**。所以先断五个分组都在，
    // 再展开「模型与 Agent」验证子项确实回来——断的是"折叠器真能打开"，不靠侥幸。
    const GROUPS = ['通用', '模型与 Agent', '插件与连接', '远程访问', '历史与诊断'];
    for (const label of GROUPS) {
      await expect(sideBar.getByRole('button', { name: label, exact: true })).toBeVisible({ timeout: MOUNT_TIMEOUT });
    }
    await sideBar.getByRole('button', { name: '模型与 Agent', exact: true }).click();
    await expect(sideBar.getByRole('button', { name: '模型配置', exact: true })).toBeVisible({ timeout: MOUNT_TIMEOUT });
    await expect(sideBar.getByRole('button', { name: '技能管理', exact: true })).toBeVisible({ timeout: MOUNT_TIMEOUT });
    // 侧栏不该出现「注册表缺失」——引用不到就显式摆出来，这条是防注册表漂移
    await expect(sideBar.getByText(/导航注册表缺失/)).toHaveCount(0);
  });

  test('3.1 页面基础渲染', async ({ page }) => {
    const content = await page.textContent('body');
    expect(content).toBeTruthy();
    expect(content!.length).toBeGreaterThan(50);
  });

  test('3.2 无 JavaScript 错误', async ({ page }) => {
    const errors: string[] = [];
    page.on('console', msg => {
      if (msg.type() === 'error') {
        errors.push(msg.text());
      }
    });

    // 模型配置由后端启动竞态决定可达性（见 2026-08-31 suite flaky），mock 掉以专注页面自身错误
    await page.route('**/api/ai/model-config', route =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: { models: [], defaultModelId: null } }) })
    );

    await page.goto('/');
    // 这条测的是"有没有未捕获错误"，所以要先让页面真的挂起来再开始数错误：
    // 等壳的活动栏出现（不等 networkidle，理由见文件顶部 beforeEach 的注释）
    await expect(page.getByRole('navigation', { name: '活动项' })).toBeVisible({ timeout: MOUNT_TIMEOUT });

    const criticalErrors = errors.filter(e => 
      !e.includes('favicon') && 
      !e.includes('404') &&
      !e.includes('WebSocket') &&
      !e.includes('Failed to load resource') &&
      !e.includes('[antd:') &&
      !e.includes('fallback to IndexedDB') &&
      // App.tsx 与 useSettingsStore 分别拉取 /api/ai/model-config（既有架构双入口），
      // 页面加载竞态下其中一个请求被 abort 属于已知环境抖动（页面有 Alert + 重试兜底），
      // 已确认非 JS 崩溃/未捕获异常（2026-08-31 E2E 基线）
      !e.includes('[App] 拉取模型配置失败')
    );

    expect(criticalErrors).toHaveLength(0);
  });
});