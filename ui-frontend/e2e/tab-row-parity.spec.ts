/**
 * 标签行对标浏览器（2026-10-03 用户：「标签页做的不好，你得对标 edge/google」）。
 *
 * 截图上的症状：9 个标签被压成「梗…」「测试小说_…」，而且看不出哪个是当前页。
 * 根因是 `.ds-editor-tab` 只有 `max-width: 260px` 而**没有最小宽度**——flex 想压多细就压
 * 多细；活动标签还独享 `flex-shrink: 0`，把邻居挤得更狠；放不下时没有任何替代出口。
 *
 * Chrome/Edge 的做法是：等宽 + 上下限，压到下限就横向滚动并给一个「列出所有标签页」的
 * 下拉。这条 spec 量的是这些在真浏览器里成立不成立（jsdom 没有布局，量不到宽度）。
 *
 * 标签从 localStorage 直接种：`useEditorTabsStore` 本来就读这个键恢复标签，且恢复时
 * **不校验对象是否还存在**（删除后的标签靠名称快照继续显示）。所以种标签不是造假——
 * 它就是用户攒出 9 个标签后刷新页面的那条真实路径。反过来靠 API 现开作品是不行的：
 * 隔离栈只种 1 部作品（实测 novels.length=1），断言会先死在数据上。
 */
import { test, expect } from '@playwright/test';
import { blockIncubationWrites } from './blockIncubationWrites';

/** 5 个功能页标签 + 4 个作品标签 = 用户截图上那个 9。
 *  kind 不能省：useEditorTabsStore 的恢复过滤器要求 kind 是四个已知值之一，
 *  缺字段的项会被静默丢掉（实测种 9 个只渲染 5 个）。 */
const PAGE_TABS = [
  { key: 'page:materials', kind: 'page', id: 'materials', path: '/inspirations', title: '素材与灵感' },
  { key: 'page:market', kind: 'page', id: 'market', path: '/market', title: 'AI 扫榜/排行榜' },
  { key: 'page:memes', kind: 'page', id: 'memes', path: '/meme3', title: '梗库' },
];
const TAIL_TABS = [
  { key: 'page:ai', kind: 'page', id: 'ai', path: '/ai/skills', title: 'AI 能力' },
  { key: 'page:system', kind: 'page', id: 'system', path: '/settings', title: '模型与设置' },
];
const NOVEL_TABS = ['17780967501', '17780967502', '17780967503', '17780967504'].map((id) => ({
  key: `novel:${id}`,
  kind: 'novel',
  id,
  path: `/chapters/${id}`,
  // 故意同名前缀：用户截上就是靠这个互相认不出，完整标题必须由列表给
  title: `测试小说_${id}`,
}));
/** 首尾都放功能页：要点击的 first/last 落在真路由上，不落到没开过的作品上 */
const SEEDED = [...PAGE_TABS, ...NOVEL_TABS, ...TAIL_TABS];

test.beforeEach(async ({ page }) => {
  await blockIncubationWrites(page);
  await page.addInitScript((tabs) => {
    localStorage.setItem('editor-tabs-v1', JSON.stringify(tabs));
  }, SEEDED);
});

test('标签行：宽窗口等分可读、窄窗口有下限并滚动、溢出给标签列表出口、切换自动滚进视野', async ({ page }) => {
  test.setTimeout(180_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/market');

  const tabs = page.locator('.ds-editor-tab');
  const total = SEEDED.length;
  await expect(tabs).toHaveCount(total);

  /** 量一轮几何：宽度、标题是否可见、条有没有吃满行 */
  const geometry = async () => page.evaluate(() => {
    const row = document.querySelector('.ds-editor-tabrow')!;
    const strip = document.querySelector('.ds-editor-tabs')!;
    const els = Array.from(document.querySelectorAll<HTMLElement>('.ds-editor-tab'));
    return {
      rowW: row.clientWidth,
      stripW: strip.clientWidth,
      scrollW: strip.scrollWidth,
      widths: els.map((e) => e.offsetWidth),
      labelW: els.map((e) => e.querySelector<HTMLElement>('.ds-editor-tab-label')!.offsetWidth),
      labelVisible: els.map((e) => {
        const l = e.querySelector<HTMLElement>('.ds-editor-tab-label')!;
        return getComputedStyle(l).display !== 'none' && l.offsetWidth > 0;
      }),
      tight: strip.className.includes('tight'),
      hasMenu: !!document.querySelector('.ds-editor-tab-overflow-btn'),
    };
  });

  // 1) 宽窗口：Chrome 式等分 + 条吃满行 + 谁都不许没字
  const wide = await geometry();
  console.info(`[tab-parity] 1440 行宽=${wide.rowW} 条宽=${wide.stripW} 各标签=${JSON.stringify(wide.widths)} 标题宽=${JSON.stringify(wide.labelW)}`);
  expect(wide.tight, '又出现了"藏掉标题"的窄态').toBe(false);
  expect(wide.labelVisible.every(Boolean), '有标签没标题 = 又塌成小方块了').toBe(true);
  // 等分：最宽最窄差不超过 2px（长标题不得独占，之前 260px 上限把「梗库」挤到只剩 9px）
  expect(Math.max(...wide.widths) - Math.min(...wide.widths)).toBeLessThanOrEqual(2);
  expect(Math.min(...wide.widths)).toBeGreaterThanOrEqual(68);
  expect(Math.max(...wide.widths)).toBeLessThanOrEqual(240);
  // 条必须吃满行（上一版 1608 的行只用到 1315，右边 300px 是死的）
  expect(wide.stripW).toBeGreaterThan(wide.rowW - 40);
  await expect(page.getByRole('button', { name: '列出所有标签页' })).toHaveCount(0);

  // 2) 窄窗口：还是等分、还是有标题，放不下时给 ▼ + 横向滚动（不是把字藏光）
  await page.setViewportSize({ width: 900, height: 900 });
  await page.waitForTimeout(600);
  const narrow = await geometry();
  console.info(`[tab-parity] 900 行宽=${narrow.rowW} 条宽=${narrow.stripW} scrollW=${narrow.scrollW} 各标签=${JSON.stringify(narrow.widths)}`);
  expect(narrow.tight, '窄窗口也不许出现"藏掉标题"的窄态').toBe(false);
  expect(narrow.labelVisible.every(Boolean), '窄窗口有标签丢了标题').toBe(true);
  expect(Math.min(...narrow.widths)).toBeGreaterThanOrEqual(68); // 下限之下改为滚动
  expect(narrow.scrollW).toBeGreaterThan(narrow.stripW);         // 确实放不下 → 该出出口
  const more = page.getByRole('button', { name: '列出所有标签页' });
  await expect(more).toBeVisible();

  // 3) 列表里是完整标题——四个同名前缀的标签靠这个分辨，不再是谁都认不出的「测试小说_…」
  await more.click();
  const menu = page.getByRole('menu', { name: '标签页列表' });
  await expect(menu.getByText('AI 扫榜/排行榜')).toBeVisible();
  await expect(menu.getByText('模型与设置')).toBeVisible();
  await expect(menu.locator('.ds-editor-tab-list-row')).toHaveCount(total);
  // Escape 就能收（原生菜单语义；上一版只认"点别处"，脚本只能再点一次按钮把它关掉）
  await page.keyboard.press('Escape');
  await expect(menu).toBeHidden();

  // 4) 切换标签时自动把活动标签滚进视野（Chrome/Edge 同语义：从列表里点一个看不见的标签，
  //    标签条自己滚过去，而不是让用户先去找横向滚动条）。
  //    必须"先切到别的、再点最后一个"：列表项是 if(!active) navigate，直接点已经活动的那
  //    个是空操作——第一版就断在此处，误测成"自动滚动坏了"（实测 scrollLeft 恒 0）。
  await tabs.first().click();
  // 用"活动标签是谁"当同步点，不能用 toHaveCount(1)：屏幕上永远恰好一个活动标签，
  // 那条断言在任何时刻都成立，于是读到的是切换前的旧几何（上一版就是这么误报"没自动滚"）
  await expect(page.locator('.ds-editor-tab-active')).toHaveAttribute('title', '素材与灵感');
  const before = await page.evaluate(() => document.querySelector<HTMLElement>('.ds-editor-tabs')!.scrollLeft);
  expect(before, '点最左边的标签却把条滚走了').toBeLessThanOrEqual(1);

  await more.click();
  const menu2 = page.getByRole('menu', { name: '标签页列表' });
  await expect(menu2).toBeVisible();
  const lastTitle = await tabs.last().getAttribute('title');
  await menu2.locator('.ds-editor-tab-list-item').last().click();
  await expect(page.locator('.ds-editor-tab-active')).toHaveAttribute('title', lastTitle ?? '');

  let measured: { scrollLeft: number; inView: boolean; activeTitle: string | null } | null = null;
  await expect
    .poll(async () => {
      measured = await page.evaluate(() => {
        const strip = document.querySelector<HTMLElement>('.ds-editor-tabs')!;
        const active = strip.querySelector<HTMLElement>('.ds-editor-tab-active')!;
        const sr = strip.getBoundingClientRect();
        const ar = active.getBoundingClientRect();
        return {
          scrollLeft: strip.scrollLeft,
          inView: ar.right <= sr.right + 1 && ar.left >= sr.left - 1,
          activeTitle: active.getAttribute('title'),
        };
      });
      return measured.inView && measured.scrollLeft > 1;
    }, { timeout: 5_000, message: '活动标签没被自动滚进可视范围（见上一条 [tab-parity] 日志）' })
    .toBe(true);
  const scrolled = measured!;
  console.info(`[tab-parity] 从列表点最后一个标签「${lastTitle}」后：${JSON.stringify(scrolled)}`);
  expect(scrolled.activeTitle, '点列表最后一项没切过去').toBe(lastTitle);
  // 两个都断：光看 inView 会被"根本没滚动但恰好露边"糊过去，光看 scrollLeft 看不出滚对了没有
  expect(scrolled.scrollLeft, '活动标签在右边但标签条没滚').toBeGreaterThan(1);
  expect(scrolled.inView, '活动标签没被自动滚进可视范围').toBe(true);

  // 5) 右键标签 = Chrome 那套菜单。jsdom 里 fireEvent 能直接调 onContextMenu，
  //    量不到"浏览器是否允许右键菜单被弹出/是否遮挡"，所以这条必须在真浏览器里跑。
  const tabTitles = () => tabs.locator('.ds-editor-tab-label').allTextContents();
  await tabs.nth(2).click({ button: 'right' });
  const cmenu = page.getByRole('menu', { name: '标签页操作' });
  await expect(cmenu.getByRole('menuitem', { name: '关闭标签' })).toBeVisible();
  await expect(cmenu.getByRole('menuitem', { name: '关闭右侧标签页' })).toBeEnabled();
  // 菜单不许把标签行本身盖住（盖住了就永远点不到第二项）
  await expect(cmenu.getByRole('menuitem', { name: '关闭其他标签页' })).toBeEnabled();
  await page.keyboard.press('Escape');
  await expect(cmenu).toBeHidden();

  await tabs.nth(2).click({ button: 'right' });
  await cmenu.getByRole('menuitem', { name: '关闭其他标签页' }).click();
  await expect(tabs).toHaveCount(1);
  // 关完停在被右键的那个标签上，而不是留一个"活动标签已经不存在"的悬空态
  await expect(page.locator('.ds-editor-tab-active')).toHaveAttribute('title', '梗库');
  await expect(page).toHaveURL(/\/meme3$/);

  // 6) 拖拽重排（Chrome/Edge/VS Code 都有；没有 draggable 属性时浏览器根本不会起拖，
  //    所以这一条同样是 jsdom 测不到的一类）
  await page.goto('/market'); // 整页导航 → addInitScript 重新种回 9 个标签
  await expect(tabs).toHaveCount(total);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.waitForTimeout(400);
  const order = await tabTitles();
  await tabs.first().dragTo(tabs.nth(2));
  const after = await tabTitles();
  console.info(`[tab-parity] 拖拽前=${JSON.stringify(order)} 拖拽后=${JSON.stringify(after)}`);
  expect(after, '把第 1 个标签拖到第 3 个上却没换位数').toEqual([
    order[1], order[2], order[0], ...order.slice(3),
  ]);
  // 顺序必须写进 localStorage（store 的持久化就是刷新恢复的依据）。
  // 这里不能用 page.reload 验：本用例的 addInitScript 每次导航都重新种 9 个标签，
  // 重载只会把顺序盖回初始值，测出来的是"种标签脚本"而不是"重排被记住"。
  const persisted = await page.evaluate(() => {
    const raw = JSON.parse(localStorage.getItem('editor-tabs-v1') ?? '[]');
    return Array.isArray(raw) ? raw.map((t: any) => t.title) : null;
  });
  expect(persisted, '拖完没写回 localStorage，刷新就回到原顺序').toEqual(after);

  // 7) 幽灵标签：种进来的 4 条指向的是不存在的作品（隔离库里只有 1 部真作品）。
  //    前面那几步都在功能页上，作品列表压根没加载过 —— 那一刻标签**不该**被收走
  //    （防误杀：刷新头几秒数组本来就是空的）。去书架把数据层加载起来之后，
  //    2026-10-22 起幽灵标签被对账**自动关闭**（旧版挂「已删除」灰字等手关，点了落死页）。
  //    用户此刻在书架上、没看着任何被删对象，所以路由不许被带跑，标签条从 9 收到 5。
  await page.goto('/');
  await expect
    .poll(async () => tabs.count(), { timeout: 30_000 })
    .toBe(total - NOVEL_TABS.length);
  expect(await page.locator('.ds-editor-tab-ghost').count(), '收走要干净，不许剩半条灰字').toBe(0);
  console.info(`[tab-parity] 幽灵标签已自动收走，剩 ${await tabs.count()} 条`);
});
