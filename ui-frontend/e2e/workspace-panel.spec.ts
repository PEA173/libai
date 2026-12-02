import { test, expect, type Page } from '@playwright/test';

/**
 * 左侧「工作区」面板：**常驻**（真实几何断言）。
 *
 * 本文件前身是 T-207 的「面板按页显隐」，断的是「扫榜/设置/历史对话/模型配置这些页面
 * 侧栏应当隐藏」。T-378 把判据从 `==="show"` 翻成 `!=="hide"`（缺省即常驻），
 * 并删掉了 cover/market/drama 的 `workspacePanel: 'hide'`；T-408 又把活动栏并入侧栏
 * （`.ds-activity-bar` 与 ActivityBar.tsx 已删，面板行改住 `.ds-side-panel-list`）。
 * 于是那批断言与实现正好相反 —— 每跑一次都是红的，而红的原因跟任何人的改动都无关。
 * T-410 按新语义改写：不再断言「某页隐藏」，改为断言 **任何功能页都常驻一列，且只有一列**。
 *
 * 为什么仍然放在 e2e 而不是 vitest：jsdom 不做布局，getBoundingClientRect 恒为 0，
 * 「主区被侧栏挤掉多少」在那边断不出来。这里量的是像素：主区左偏移必须正好等于
 * 「侧栏宽 + 把手宽」，右缘必须顶到视口右缘 —— 多一条空白列、少一条分隔线都会露馅。
 *
 * 每个用例先等到壳画完（`.ds-editor-part` 出现）再量，避免拿首帧的空盒子当结论。
 */

/* 宽度全部现场量、不写死：侧栏 260px（用户可拖宽）、把手 .ds-side-bar-resizer 4px
   —— 写死一个数字，改版那天这条用例会替 bug 背书。
   T-408：活动栏已并入侧栏，左侧不再是「48px 竖条 + 侧栏」两片。 */
const VIEWPORT = { width: 1440, height: 900 };

async function openShell(page: Page, path: string) {
  await page.setViewportSize(VIEWPORT);
  // dev server 的 HMR 全量刷新偶尔把导航打断（net::ERR_ABORTED）：重试一次，
  // 免得把「服务端刷新」误报成「面板没了」这种结论性失败。
  try {
    await page.goto(path, { waitUntil: 'domcontentloaded' });
  } catch {
    await page.waitForTimeout(2000);
    await page.goto(path, { waitUntil: 'domcontentloaded' });
  }
  await page.waitForSelector('.ds-editor-part', { timeout: 60_000 });
  // 首帧即终态：再等一拍只为了确认没有「先不画再补上」的迟到挂载
  await page.waitForTimeout(400);
}

async function geometry(page: Page) {
  return page.evaluate(() => {
    const rect = (sel: string) => {
      const el = document.querySelector(sel);
      return el ? el.getBoundingClientRect() : null;
    };
    const main = rect('.ds-editor-part')!;
    const aside = rect('aside.ds-side-bar');
    const resizer = rect('.ds-side-bar-resizer');
    const panelList = document.querySelector('.ds-side-panel-list');
    const header = document.querySelector('.ds-side-bar-header');
    const body = document.querySelector('.ds-side-bar-body');
    return {
      mainLeft: Math.round(main.left),
      mainRight: Math.round(main.right),
      mainWidth: Math.round(main.width),
      asidePresent: !!aside,
      asideWidth: aside ? Math.round(aside.width) : 0,
      // 整个文档里 aside.ds-side-bar 的个数：「只有一列」靠它兜底（T-408 之后不许再有第二列图标条）
      asideCount: document.querySelectorAll('aside.ds-side-bar').length,
      resizerPresent: !!resizer,
      resizerWidth: resizer ? Math.round(resizer.width) : 0,
      // T-408 已删的活动栏：它要是回来，侧栏就会被挤成第二列
      legacyActivityBarPresent: !!document.querySelector('.ds-activity-bar'),
      panelListPresent: !!panelList,
      panelListInsideAside: !!panelList?.closest('aside.ds-side-bar'),
      headerTitle: (header?.textContent ?? '').trim(),
      bodyChildren: body ? body.children.length : 0,
      vw: window.innerWidth,
    };
  });
}

/** 新语义的公共断言：这一页左侧常驻一列，且几何上没有多余/缺失的横向占用。 */
async function expectPanelPermanent(page: Page, path: string, expectedTitle?: string) {
  await openShell(page, path);
  const g = await geometry(page);

  expect(g.asidePresent, `${path} 该有左侧工作区面板（T-378 起缺省常驻）`).toBe(true);
  expect(g.asideCount, `${path} 只该有一列侧栏`).toBe(1);
  expect(g.asideWidth, `${path} 侧栏宽度该大于 0`).toBeGreaterThan(0);
  expect(g.resizerPresent, `${path} 侧栏宽度把手该在`).toBe(true);
  expect(g.resizerWidth, `${path} 把手宽度该大于 0`).toBeGreaterThan(0);

  // 主区左偏移 = 侧栏 + 把手：一段不多一段不少（多的是空白列，少的是压住内容的叠层）
  expect(g.mainLeft, `${path} 主区左偏移应等于 侧栏 + 把手`).toBe(g.asideWidth + g.resizerWidth);
  expect(g.mainRight, `${path} 主区右缘应到视口右缘`).toBe(g.vw);
  expect(g.mainWidth / g.vw, `${path} 主区被侧栏挤掉后仍应占视口大部分`).toBeGreaterThan(0.5);
  expect(g.mainWidth / g.vw, `${path} 主区不该还是占满（那说明侧栏没占位）`).toBeLessThan(0.9);

  // T-408 的结构：面板行住在侧栏列内，不是另一条竖条；已删的活动栏不许复活
  expect(g.legacyActivityBarPresent, `${path} 不该再有 .ds-activity-bar（T-408 已删）`).toBe(false);
  expect(g.panelListPresent, `${path} 侧栏面板行（.ds-side-panel-list）该在`).toBe(true);
  expect(g.panelListInsideAside, `${path} 面板行该在 aside.ds-side-bar 之内`).toBe(true);

  // 常驻不等于「留一条空列」：头部有字，正文有内容
  expect(g.headerTitle.length, `${path} 侧栏头部该有标题文字`).toBeGreaterThan(0);
  if (expectedTitle) expect(g.headerTitle, `${path} 侧栏标题应是这一组的名字`).toContain(expectedTitle);
  expect(g.bodyChildren, `${path} 侧栏正文不该是空壳`).toBeGreaterThan(0);

  return g;
}

test.describe('T-410 面板常驻（真实几何）', () => {
  /* T-378 后没有任何活动项声明 hide：这七条就是「点了没反应、侧栏不见了」那个报障的反面。
     标题按组给：设置组的四页共用「设置」这个面板名（panelTitle），其余用活动项标题。 */
  const PERMANENT: Array<[string, string]> = [
    ['/market', 'AI 扫榜'],
    ['/settings', '设置'],
    ['/history', '设置'],
    ['/ai/models', '设置'],
    ['/ai/skills', '设置'],
    ['/plugins', '设置'],
    ['/cover', '封面创作'],
    ['/creative/drama', '漫剧工坊'],
  ];

  for (const [path, title] of PERMANENT) {
    test(`常驻：${path} 左侧仍有一列，且只有一列`, async ({ page }) => {
      await expectPanelPermanent(page, path, title);
    });
  }

  test('c. 作品页与章节编辑器：面板仍在（回归）', async ({ page, request }) => {
    const home = await expectPanelPermanent(page, '/');

    // 用库里真实存在的一本书打开编辑器；没有数据就退回到任一作品路由（面板判定与数据无关）
    const res = await request.get('/api/novel/list').catch(() => null);
    let id = 'bridge-42';
    if (res && res.ok()) {
      const body = await res.json().catch(() => null);
      const first = body?.data?.novels?.[0]?.id;
      if (first) id = `bridge-${first}`;
    }
    const editor = await expectPanelPermanent(page, `/chapters/${id}`);
    // 章节目录/作品树是这一组真正的导航：正文必须画出来
    expect(editor.bodyChildren).toBeGreaterThan(0);
    // 两页的列宽一致：切页面只换正文，不换列宽
    expect(editor.asideWidth).toBe(home.asideWidth);
  });

  test('e. 跨页切换不留第二条左栏/空白列：列宽与偏移逐像素不变', async ({ page }) => {
    const shelf = await expectPanelPermanent(page, '/');
    const market = await expectPanelPermanent(page, '/market');
    // T-207 时代这里断的是「省下来的横向空间正好是侧栏 + 把手」；面板常驻后
    // 该省的 0 像素也不该省：两页的列宽/主区宽度必须一模一样。
    expect(market.asideWidth).toBe(shelf.asideWidth);
    expect(market.mainLeft).toBe(shelf.mainLeft);
    expect(market.mainWidth).toBe(shelf.mainWidth);
    expect(market.asideCount).toBe(1);

    // 来回切一次：回来时列宽与偏移都复原，没有余量漂移
    const back = await expectPanelPermanent(page, '/');
    expect(back.asideWidth).toBe(shelf.asideWidth);
    expect(back.mainLeft).toBe(shelf.mainLeft);
    expect(back.mainWidth).toBe(shelf.mainWidth);
  });

  test('f. 命令面板跨组跳转后左栏仍在（不被目标页吞掉）', async ({ page }) => {
    await openShell(page, '/market');
    await page.keyboard.press('Control+Shift+P');
    const input = page.getByLabel('搜索页面或功能');
    await expect(input).toBeVisible();
    await input.fill('模型配置');
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/\/ai\/models$/);
    // 头部换名要等 React 提交：toHaveURL 在 pushState 那一刻就过了，而 /ai/models 的
    // lazy 块首次编译能把侧栏换视图拖后（novel-app.spec 同一处踩过）。
    // 用会自动重试的断言等它落定，再量像素——否则量到的是上一页的侧栏。
    await expect(page.locator('.ds-side-bar-header')).toContainText('设置', { timeout: 20_000 });
    // 落地页确认没变样：左栏还在、只有一列、主区让位宽度解释得通
    const g = await geometry(page);
    expect(g.asidePresent, '/ai/models 跳转后左栏该还在').toBe(true);
    expect(g.asideCount).toBe(1);
    expect(g.mainLeft).toBe(g.asideWidth + g.resizerWidth);
  });

  test('设置组内互跳后左栏仍在（技能管理 → 插件）', async ({ page }) => {
    await openShell(page, '/ai/skills');
    await page.keyboard.press('Control+Shift+P');
    await page.getByLabel('搜索页面或功能').fill('插件');
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/\/plugins$/);
    const g = await geometry(page);
    expect(g.asidePresent, '/plugins 该常驻左栏').toBe(true);
    expect(g.panelListInsideAside).toBe(true);
    expect(g.bodyChildren, '/plugins 左栏正文不该是空壳').toBeGreaterThan(0);
  });
});
