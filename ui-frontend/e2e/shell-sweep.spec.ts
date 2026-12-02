/**
 * 壳层路由冒烟（VS Code 外壳改造 · Task 13 的可重跑版本）
 *
 * 覆盖 47 条 URL 里所有**有独立页面**的路径，每个路径只问三件事：
 * 1. 壳在不在：活动栏 8 项 + 编辑区第二行（面包屑）
 * 2. 面包屑的页面名对不对——加壳后页面名由壳统一显示，
 *    任何一条落到「书架主页」就是拿别的页面的名字冒充自己
 * 3. 正文不是空白、且没有未捕获的 JS 异常
 *
 * 刻意不断言业务内容（那是各页自己的事），因此这条能当外壳回归用：
 * 改 MainLayout / pageTitle / activityRegistry 任何一处，这里立刻知道。
 */
import { test, expect, type Page, type APIRequestContext } from '@playwright/test';
import { blockIncubationWrites } from './blockIncubationWrites';
// MOUNT_TIMEOUT 与「从侧栏点开一个真实项目」两处逻辑与 ai-panel-sessions.spec.ts 共用，
// 放在 e2e/openProject.ts：同一个事实放两个地方，改一处就会让另一处静默变假绿。
import { MOUNT_TIMEOUT, openProjectFromSideBar } from './openProject';

// 逐页走查会访问书架/项目页，store 的轮询可能把拉回来的远端副本再 PUT 回去；
// 门禁不该写开发库（详见 blockIncubationWrites.ts）
test.beforeEach(async ({ page }) => {
  await blockIncubationWrites(page);
});

/*
 * MOUNT_TIMEOUT 是「等页面挂载」用的超时，不是用来放宽语义断言。
 * 62 条用例串在一个 worker 里跑时，每条都是 lazy 页在 dev server 上首次编译，
 * /settings/health 这类重页面实测会越过 20s（单跑 2/2 全绿、整门禁里红过一次）。
 * 语义断言（活动栏数量、面包屑文案）仍走默认超时，所以放宽这里不会把真 bug 洗白。
 */

interface RouteCase {
  path: string;
  /** 期望的面包屑页面名；省略 = 本页只验渲染，不验名字（原因见 cases 里的注释） */
  crumb?: string;
  /** 本页认领了编辑区第二行（页头桥进来替换面包屑文字），此时不该再有面包屑 */
  claimsRow?: boolean;
  /** 需要的真实数据 id 种类，运行时从后端取，避免写死本机数据 */
  needs?: 'novel' | 'project';
  /**
   * 该地址不属于任何活动项（错误页 / 兜底 404）。此时壳的三处消费方都不许表态：
   * 活动栏 0 个激活项、侧栏头部写「工作区」、面包屑没有视图段。
   * 以前这里回落「作品」，等于壳替没人认领的页面编了一个归属。
   */
  unowned?: boolean;
  /**
   * 该地址打开了一个具体对象（作品 / 孵化项目）。取值 = 对象名前的类别词。
   *
   * T-412 实测新结构：打开对象时面包屑行**收敛成一层对象名**
   * （WorkbenchToolbar.breadcrumbLayers：objectLabel 存在就 return [objectLabel]），
   * 渲染成 .ds-breadcrumb-obj 而不是 .ds-breadcrumb-current；
   * 页面名搬到了标题栏命令中心（.ds-command-center .ds-cc-page）。
   * 所以对象页不是"没有页面名"，而是**页面名换了位置**——两端都断，少一端都算壳替页面编身份。
   */
  objectKind?: string;
}

const STATIC_CASES: RouteCase[] = [
  { path: '/', crumb: '书架主页' },
  { path: '/incubate', crumb: '新建孵化作品' },
  { path: '/inspirations', crumb: '灵感暂存箱' },
  { path: '/fusion', crumb: '融合工作台' },
  { path: '/market', crumb: 'AI 扫榜' },
  { path: '/ranking', crumb: '排行榜' },
  { path: '/settings', crumb: '系统设置' },
  { path: '/ai/models', crumb: '模型配置' },
  { path: '/ai/skills', crumb: '技能管理' },
  { path: '/learning', crumb: '学习引擎' },
  /* 学习引擎 2026-10-04 从书架抽屉升为独立页面；旧地址 /ai/learning 只做重定向 */
  { path: '/meme3', crumb: '梗雷达' },
  { path: '/meme3/workshop', crumb: '梗分析台' },
  { path: '/meme3/space', crumb: '梗空间' },
  { path: '/meme3/apply', crumb: '作品应用' },
  { path: '/meme3/incubation', crumb: '孵化记录' },
  /* /pipeline/* 七页已于 2026-09-30 整体移除（creation pipeline 调试控制台），
     连同其活动栏项一起删掉，这里同步删除用例。*/
  { path: '/404', crumb: '页面不存在', unowned: true },
  { path: '/500', crumb: '服务异常', unowned: true },
];

/** 带参数的页面：真实 id 从后端取，取不到就整组跳过而不是伪造一个 */
const PARAM_CASES: RouteCase[] = [
  // 这五条都打开了「作品」这个对象：面包屑行只剩对象名，页面名在标题栏命令中心
  { path: '/books/{novel}/detail', crumb: '作品详情', needs: 'novel', objectKind: '作品' },
  { path: '/books/{novel}/settings', crumb: '作品设置', needs: 'novel', objectKind: '作品' },
  { path: '/chapters/{novel}', crumb: '章节编辑器', needs: 'novel', objectKind: '作品' },
  { path: '/incubate/{project}/workspace', claimsRow: true, needs: 'project' },
  // 工具子页的名字与工具条同源（reader/toolLabels.ts），这里钉住两端不会漂移
  { path: '/chapters/bridge-{novel}/tools/read', crumb: '阅读', needs: 'novel', objectKind: '作品' },
  { path: '/chapters/bridge-{novel}/tools/graph', crumb: '人物关系', needs: 'novel', objectKind: '作品' },
];

async function firstNovelId(request: APIRequestContext): Promise<string | null> {
  const res = await request.get('/api/novel/list');
  if (!res.ok()) return null;
  const body = (await res.json()) as { data?: { novels?: Array<{ id?: string | number }> } };
  const id = body?.data?.novels?.[0]?.id;
  return id === undefined || id === null ? null : String(id);
}

/** 单次访问：收集未捕获异常，再问壳的三件事 */
async function visitAndCheck(
  page: Page,
  pathname: string,
  crumb?: string,
  claimsRow?: boolean,
  unowned?: boolean,
  objKind?: string,
) {
  const errors: string[] = [];
  page.on('pageerror', (err) => errors.push(err.message));

  await page.goto(pathname);

  // T-408 把活动栏并入侧栏（ActivityBar.tsx 已删）：面板行的 landmark 是
  // nav[aria-label="活动项"]（.ds-side-panel-list），不再是 name: '活动栏'。
  const panelRows = page.getByRole('navigation', { name: '活动项' });
  // 刻意不写死「恰好 N 项」：那份名单只在 novel-app 2.2 里钉一次（TITLES 数组）。
  // 这里再抄一个数字，就等于把同一个事实放两个地方——活动栏增删一项时 45 条用例全红
  // （实测：另一个会话删掉「质检」后 38/45 红在这一行上）。
  // 只留一个下界，用于抓"活动栏几乎没渲染出来"这种真崩法。
  // 它同样是"等挂载"：一个文件里最先跑的几条要付 vite 冷编译的钱，
  // 默认 5s 实测会在 '/'·'/incubate'·'/inspirations'·'/fusion' 四条上齐刷刷白屏
  // （截图整页全白，活动栏一个按钮都还没渲染）。真崩了 30s 后照样红。
  await expect(panelRows.getByRole('button').nth(4)).toBeVisible({ timeout: MOUNT_TIMEOUT });
  if (unowned) {
    // 无主地址：0 个激活项。恰好 1 个说明 matchActivityId 又开始兜底冒充某个视图
    await expect(panelRows.locator('[aria-current="page"]')).toHaveCount(0);
    await expect(page.locator('.ds-side-bar-header')).toHaveText('工作区');
    await expect(page.locator('.ds-breadcrumb-item')).toHaveCount(0);
    // 正文给解释而不是留空白（空白侧栏会被读成"壳坏了"）
    await expect(page.locator('.ds-side-empty')).toHaveText(/不属于任何视图/);
  } else {
    // 有且只有一个激活项：0 个说明 URL→活动项的映射断了，>1 说明匹配器串了
    await expect(panelRows.locator('[aria-current="page"]')).toHaveCount(1);
  }
  await expect(page.locator('.ds-editor-breadcrumb')).toBeVisible();

  if (claimsRow) {
    // 认领了这条行的页面：面包屑文字必须让位，行里改放该页自己的页头。
    // 用文本而不是 getByRole：页头要等 store 把项目拉回来才挂载，
    // 默认 5s 抢跑过（实测硬加载同一个地址要 2-4s 才出这条行）。
    const row = page.locator('.ds-editor-breadcrumb');
    await expect(row).toContainText('返回书架', { timeout: MOUNT_TIMEOUT });
    await expect(row.locator('.ds-breadcrumb')).toHaveCount(0);
    // 这条行只有 32px：内容撑出去就会被裁（本轮已栽过一次角标被切），所以量一次
    await expectRowFitsItsContent(page);
  } else if (crumb && objKind) {
    /* 对象页（T-412 实测的结构）：面包屑行只留一层对象名，页面名在标题栏命令中心。
       两端都钉——行里必须是「类别 · 名字」，栏里必须是这一页的页面名。
       只钉一端就会漏掉本轮的真缺陷形态：行里换了内容、页面名却没人管。 */
    await expect(page.locator('.ds-editor-breadcrumb .ds-breadcrumb-obj')).toHaveText(
      new RegExp(`^${objKind} · `),
    );
    // 「只留一层」是 WorkbenchToolbar 的显式判决，行里不该再有第二段页面名
    await expect(page.locator('.ds-editor-breadcrumb .ds-breadcrumb-current')).toHaveCount(0);
    await expect(page.locator('.ds-command-center .ds-cc-page')).toHaveText(crumb);
  } else if (crumb) {
    await expect(page.locator('.ds-editor-breadcrumb .ds-breadcrumb-current')).toHaveText(crumb);
  }

  // 正文出现真内容（Suspense 兜底只有一个 Spin，取不到标题/按钮/卡片）
  const main = page.locator('main');
  await expect(main.locator('h1,h2,h3,h4,button,.ant-card').first()).toBeVisible({
    timeout: MOUNT_TIMEOUT,
  });

  await expectTopbarGeometry(page);
  await expectShellStacksUp(page);
  expect(errors, `${pathname} 出现未捕获异常`).toEqual([]);
}

/** 壳的四条固定高度行：内容一旦越出自己的盒子，就会把整页顶高 */
const CHROME_ROWS = [
  { sel: 'header.ant-layout-header', label: '标题栏' },
  { sel: '.ds-editor-tabrow', label: '标签行' },
  { sel: '.ds-editor-breadcrumb', label: '面包屑行' },
  { sel: 'footer.ant-layout-footer', label: '状态栏' },
] as const;

/**
 * 纵向几何守卫：壳是 height:100vh 的 flex 列，四条 chrome 行都写死了高度（35/32/32/32），
 * 但它们默认 overflow:visible —— 行内容越出盒子的那部分不会消失，而是加进
 * document 的 scrollHeight，于是「整页上下滚」而不是只有中间栏滚。
 *
 * 实测触发条件：全局 `.ant-space.ant-space-horizontal{flex-wrap:wrap}`
 * 让状态栏在内容超出可用宽度时折成第二行（1051px 宽实测 65.6px 高 / document 溢出 17px）。
 * 这条检查是整个「固定高度行被内容撑高」缺陷类的兜底：不管哪一行、不管什么原因撑高，
 * 它都会红，而不需要我们预知行是哪一个。
 */
async function expectShellStacksUp(page: Page) {
  const bad = await page.evaluate((rows) => {
    const de = document.documentElement;
    const out: string[] = [];
    const docOver = de.scrollHeight - de.clientHeight;
    if (docOver > 0.5) out.push(`document 纵向可滚 ${docOver}px（${de.scrollHeight}>${de.clientHeight}）`);
    for (const { sel, label } of rows) {
      const row = document.querySelector<HTMLElement>(sel);
      if (!row) continue;
      const r = row.getBoundingClientRect();
      // 越界的后代 = 换行/撑高的直接证据（越界方向两个都查：居中排版时折行会同时顶出上下沿）
      const over: string[] = [];
      row.querySelectorAll<HTMLElement>('*').forEach((el) => {
        const s = getComputedStyle(el);
        if (s.display === 'none' || s.visibility === 'hidden') return;
        const b = el.getBoundingClientRect();
        if (b.height < 1) return;
        if (b.bottom > r.bottom + 0.5 || b.top < r.top - 0.5) {
          const txt = (el.textContent || '').trim().slice(0, 12);
          over.push(`${el.tagName.toLowerCase()}.${(el.className || '').toString().split(' ')[0] || ''}「${txt}」${b.bottom > r.bottom + 0.5 ? '下' : '上'}越 ${Math.max(b.bottom - r.bottom, r.top - b.top).toFixed(1)}px`);
        }
      });
      if (over.length) out.push(`${label} 内容越出 ${Math.round(r.height)}px 行盒：${over.slice(0, 3).join('、')}`);
    }

    // 状态栏的退化契约：窄到放不下时**整项消失**，不许留半截项。
    // 半截的实测来源：AI 面板拖宽后状态栏可用宽度跟着变小，右组被挤到 95px，
    // 「AI 用量：94.0k」的药丸文字折成两行、探出 32px 行下沿（用户截图）。
    const groups = document.querySelectorAll('footer.ant-layout-footer > .ant-space');
    const bar = document.querySelector<HTMLElement>('footer.ant-layout-footer');
    if (!bar) return ['没有状态栏'];
    const barRect = bar.getBoundingClientRect();
    groups.forEach((g) => {
      const gr = g.getBoundingClientRect();
      const name = g.getAttribute('data-status-group') || 'group';
      [...g.children].forEach((el) => {
        const b = el.getBoundingClientRect();
        if (b.width < 1) return;
        // 两条边界都要量：条目相对**自己组**越界 = 组内裁字；
        // 相对**整条状态栏**越界 = 右组(flex-shrink:0)自己顶出行外，
        // 面板开到 800px 时实测出现过 footer 100px 而右组仍要 158px。
        for (const [edge, via] of [[gr, '组'], [barRect, '行']] as const) {
          if (b.right > edge.right + 0.5 && b.left < edge.right - 0.5) {
            out.push(
              `状态栏 ${name} 有半截项（相对${via}）：「${(el.textContent || '').trim().slice(0, 14)}」` +
                `右沿越出 ${Math.round(b.right - edge.right)}px（项宽 ${Math.round(b.width)}px，露出 ${Math.round(edge.right - b.left)}px）`,
            );
          }
        }
      });
      // 同组两项不得互相压字（第一版修法只做了 nowrap + 允许缩小，结果每项被压掉 14px，
      // 文字直接画到邻居身上——光查纵向看不出来，所以单独钉一条）
      const items = [...g.children].filter((el) => el.getBoundingClientRect().width > 0);
      for (let i = 1; i < items.length; i++) {
        const a = items[i - 1].getBoundingClientRect();
        const b = items[i].getBoundingClientRect();
        if (b.left < a.right - 0.5) {
          out.push(
            `状态栏 ${name} 组压字：「${(items[i - 1].textContent || '').trim().slice(0, 10)}」与` +
              `「${(items[i].textContent || '').trim().slice(0, 10)}」重叠 ${(a.right - b.left).toFixed(1)}px`,
          );
        }
      }
    });
    return out;
  }, [...CHROME_ROWS]);
  expect(bad, `壳纵向几何缺陷：${bad.join('；')}`).toEqual([]);
}

/**
 * 「只有中间栏滚」的正向断言（孵化工作台这类三列同高的页面）。
 *
 * 为什么 document 不滚还不够：main 一旦成为滚动者，三条 chrome 行之外的所有内容
 * （左来源栏 + 中间阶段栏 + 右 AI 栏）会整片上下移动 —— 用户看到的仍然是"整页在滚"，
 * 只是上沿没动。页面把高度写成 calc(100vh - 88px) 时实测 main 内容 481.6 / 可视 438.6，
 * 正是这一种，而它不会体现在 document 上。
 */
async function expectOnlyMiddleColumnScrolls(page: Page) {
  const bad = await page.evaluate(() => {
    const main = document.querySelector('main');
    if (!main) return ['没有 main'];
    const out: string[] = [];
    if (main.scrollHeight > main.clientHeight + 1) {
      out.push(`main 自己在滚（内容 ${main.scrollHeight} > 可视 ${main.clientHeight}）：三列整片上下移动，等于整页滚`);
    }
    // main 不滚的前提下，必须得有列级滚动容器，否则比列高的内容不可达（被裁掉且滚不到）
    const owners = [...main.querySelectorAll<HTMLElement>('*')].filter((el) => {
      const o = getComputedStyle(el).overflowY;
      return o === 'auto' || o === 'scroll';
    });
    if (!owners.length) out.push('main 内没有任何 overflow-y:auto/scroll 的容器：中间栏无法自己滚');
    return out;
  });
  expect(bad, `滚动归属错误：${bad.join('；')}`).toEqual([]);
}

/**
 * AI 面板让位的两条契约（打开面板后逐级拖窄窗口）。
 *
 * 为什么必须拖窗口而不是只测静态几档：让位量与面板宽度都是按窗口宽算出来的，
 * 而 `window.innerWidth` 在 render 里读一次不会随缩放重算——
 * 实测 1920 下打开创作 AI 助手再把窗口拖到 1100，marginRight 仍停在 800px，
 * `main` 被算成 **0 宽**，正文整个消失（必须关面板再开才恢复）。
 * 两条断言各管一种坏法：
 *   1. 正文不许被挤没（保底 400px）；
 *   2. 面板不许压住正文（marginRight 与面板宽一旦不一致就是遮盖）。
 */
test.describe('AI 面板让位', () => {
  test('打开创作 AI 助手后拖窄窗口，正文保住保底宽度且不被面板遮盖', async ({ page, request }) => {
    const novel = await firstNovelId(request);
    test.skip(!novel, '后端没有作品');
    await page.setViewportSize({ width: 1920, height: 900 });
    await page.goto(`/chapters/${novel}`);
    await page.locator('.tiptap').waitFor({ timeout: MOUNT_TIMEOUT });
    await page.locator('.ds-ai-avatar').click();
    await expect(page.getByTestId('embedded-ai-panel')).toBeVisible({ timeout: MOUNT_TIMEOUT });

    const measure = () =>
      page.evaluate(() => {
        const main = document.querySelector('main')?.getBoundingClientRect();
        const panel = document.querySelector('[data-testid="embedded-ai-panel"]')?.getBoundingClientRect();
        if (!main) return ['没有 main'];
        // 面板没渲染出来就是"点了没反应"，这条契约无从谈起——单独报出来，不许静默通过
        // （第一版用"右缘贴视口右缘的大块"猜面板，结果猜到一个 958px 的布局容器，
        //  报了个假的"压住正文 158px"，所以必须按 testid 精确取）
        if (!panel) return ['创作 AI 助手面板没有渲染（embeddedOpen 或面板挂载断了）'];
        const out: string[] = [];
        if (main.width < 400) out.push(`vw=${innerWidth} 正文只剩 ${Math.round(main.width)}px（保底 400）`);
        if (main.right > panel.left + 1) {
          out.push(
            `vw=${innerWidth} 面板压住正文 ${Math.round(main.right - panel.left)}px` +
              `（main.right=${Math.round(main.right)} panel.left=${Math.round(panel.left)}）`,
          );
        }
        return out;
      });

    for (const width of [1920, 1600, 1440, 1280, 1100]) {
      await page.setViewportSize({ width, height: 900 });
      // expect.poll：给壳体一次重算让位量的时间（resize 之后要等 React 落地），
      // 但收敛不了就是红——不是把断言放宽，是把"等"和"断"分开
      await expect
        .poll(measure, { timeout: 10000, message: `vw=${width} AI 面板让位契约被破坏` })
        .toEqual([]);
    }
  });
});

/**
 * 对话列表展开的那条契约（用户 2026-10-01 报「展开是向右挤压」）。
 *
 * 坏法很具体：宽度公式把「列表在不在」当成布尔传，展开时目标宽度写死成主面板宽 520，
 * 于是**总宽不变、260px 全从聊天列里切走**——聊天列右缘贴住视口不动、左缘被推向右边，
 * 看上去就是"整块内容被挤到右边"。实测 1440 展开前后总宽都是 520、聊天列 520→260；
 * 900 视口聊天列只剩 88px。
 * 三条断言各管一头：聊天列一字不变、面板整体加宽一列、壳体多让一列。
 */
test.describe('对话列表展开不挤压聊天列', () => {
  const read = (page: Page) =>
    page.evaluate(() => {
      const box = (sel: string) => {
        const el = document.querySelector(sel);
        if (!el) return null;
        const r = el.getBoundingClientRect();
        return { w: Math.round(r.width), left: Math.round(r.left), right: Math.round(r.right) };
      };
      return {
        panel: box('.ai-panel'),
        list: box('.ai-panel-sidebar'),
        // T-411 把三处 AI 面板并进 AssistantShell：主列不再挂 .ai-panel-main 类，
        // 改用它的稳定测试锚点。[data-ai-assistant-shell] 是壳（外框），sidebar/main 是两列。
        chat: box('[data-testid="assistant-shell-main"]'),
        main: box('main'),
        toggleLabel: document.querySelector('.ai-sidebar-toggle-btn')?.getAttribute('aria-label') ?? null,
      };
    });

  /**
   * 打开全局面板。为什么要 poll：`.ds-ai-avatar` 可见 ≠ React 已接上事件，
   * 冷编译那几秒点下去什么也不会发生（实测第一条 60s 等不到面板）。
   * 认 `.ai-panel-open` 而不是 `.ai-panel`：后者收起时也在 DOM 里（只是滑出视口）。
   */
  const openGlobalPanel = async (page: Page) => {
    await page.goto('/');
    await expect(page.locator('.ds-ai-avatar')).toBeVisible({ timeout: MOUNT_TIMEOUT });
    await expect
      .poll(
        async () => {
          if (await page.locator('.ai-panel-open').count()) return true;
          await page.locator('.ds-ai-avatar').click();
          await page.waitForTimeout(400);
          return (await page.locator('.ai-panel-open').count()) > 0;
        },
        { timeout: MOUNT_TIMEOUT, message: '点右上角 AI 头像开不出对话面板' },
      )
      .toBe(true);
    // 面板开了 + 壳是新结构：旧类名 .ai-panel-main 必须 0 命中，
    // 否则这条断言会跟着一个已死的选择器假绿（T-412 就是这么发现它过时的）
    await expect(page.locator('.ai-panel-main')).toHaveCount(0);
    await expect(page.locator('[data-ai-assistant-shell][data-open="true"]')).toBeVisible();
    await expect(page.locator('[data-testid="assistant-shell-main"]')).toBeVisible();
  };

  /**
   * 等面板宽度收敛（连续两次采样相同）。
   * 为什么不能"点完就量"：`.ai-panel` 的 width 有 0.3s 过渡，列表那一列自己还有
   * 0.25s 的 width 过渡——实测第一次跑在过渡中途取到 chat=529（应为 540），
   * 报了个假的"聊天列被切掉 11px"。等收敛不是放宽断言，是把"等"和"断"分开。
   */
  const settlePanel = async (page: Page) => {
    let prev = -1;
    await expect
      .poll(
        async () => {
          const w = (await read(page)).panel?.w ?? -1;
          const stable = w > 0 && w === prev;
          prev = w;
          return stable ? w : -1;
        },
        { timeout: 8000, message: '面板宽度一直在动，量不出稳定值' },
      )
      .toBeGreaterThan(0);
    return read(page);
  };

  test('1440 下展开：聊天列宽度不变，面板与让位各多出一列', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await openGlobalPanel(page);

    // 归一到"列表收起"这个起点：store 默认是展开的，不先归一就等于测了个反向
    if ((await read(page)).toggleLabel === '收起对话列表') {
      await page.locator('.ai-sidebar-toggle-btn').click();
    }
    await expect.poll(async () => (await read(page)).list?.w, { timeout: 8000 }).toBe(0);
    const collapsed = await settlePanel(page);

    await page.locator('.ai-sidebar-toggle-btn').click();
    await expect
      .poll(async () => (await read(page)).list?.w ?? 0, { timeout: 8000, message: '列表这一列没长出来' })
      .toBeGreaterThan(200);
    const expanded = await settlePanel(page);

    const listW = expanded.list?.w ?? 0;
    expect(expanded.chat?.w, `聊天列被列表切掉了：${collapsed.chat?.w} → ${expanded.chat?.w}`).toBe(
      collapsed.chat?.w,
    );
    expect(
      (expanded.panel?.w ?? 0) - (collapsed.panel?.w ?? 0),
      `面板没有整体加宽一列（列表 ${listW}px）`,
    ).toBe(listW);
    expect(
      (collapsed.main?.w ?? 0) - (expanded.main?.w ?? 0),
      '壳体没有跟着多让一列：面板会压住正文',
    ).toBe(listW);
    // 展开态的内容区保底是 240（比平时的 400 小，是"用户主动展开"换来的），不许再窄
    expect(expanded.main?.w ?? 0, '展开列表后正文被压没').toBeGreaterThanOrEqual(240);
    expect(
      (expanded.main?.right ?? 0) <= (expanded.panel?.left ?? 0) + 1,
      true,
      '面板遮盖正文',
    ).toBe(true);

    // 收起要能回到原样（单向门=第二次展开就无从对比）
    await page.locator('.ai-sidebar-toggle-btn').click();
    await expect.poll(async () => (await read(page)).panel?.w, { timeout: 5000 }).toBe(collapsed.panel?.w);
  });

  test('视口放不下「列表 + 聊天列下界」时，展开按钮整项消失而不是留半截', async ({ page }) => {
    await page.setViewportSize({ width: 1000, height: 900 });
    await openGlobalPanel(page);
    await expect(page.locator('.ai-sidebar-toggle-btn')).toHaveCount(0);
    const at = await read(page);
    expect(at.list?.w ?? 0, '列表被强制收起了却还是占着宽度').toBe(0);
    expect(at.chat?.w ?? 0, `聊天列只剩 ${at.chat?.w}px`).toBeGreaterThanOrEqual(320);
  });
});

/**
 * 状态栏退化阶梯的逐档扫描（一条用例，只开一次页面）。
 *
 * 为什么 5 个固定宽度不够：裁切线落在哪一项是**连续**变化的，实测
 * 820/830/840 三档上「v0.1.0」分别只露 2/12/22px——只测 820 会以为没事，
 * 830 就漏了。所以按 20px 步进扫一遍 700→1440，把整条阶梯的每个边界都踩到。
 */
test.describe('状态栏退化阶梯', () => {
  test('700→1440 逐档不得出现半截项', async ({ page }) => {
    /* T-412: the only per-test budget bump in this file, and it is about WORKLOAD not page slowness.
       38 widths (700 -> 1440 in 20px steps), each one setViewportSize + one full measure.
       Measured twice on this machine, dev server, offenders EMPTY both times:
         isolated run (--timeout=180000, source untouched): 35.3s
         inside the full shell-sweep run                  : 34.7s
       Both exceed the 30s default, and neither number is compile cost -- the full-suite run
       reuses an already-warm module graph and still lands at 34.7s. So the default budget was
       failing the test's own loop, not a product defect. Assertion is byte-for-byte unchanged:
       any item overrunning its group/row at any width still fails. */
    test.setTimeout(90_000);
    await page.setViewportSize({ width: 1440, height: 800 });
    await page.goto('/');
    await expect(page.locator('footer.ant-layout-footer [data-status-group="left"]')).toBeVisible({ timeout: MOUNT_TIMEOUT });

    const offenders: string[] = [];
    for (let width = 700; width <= 1440; width += 20) {
      await page.setViewportSize({ width, height: 800 });
      const bad = await page.evaluate(() => {
        const bar = document.querySelector('footer.ant-layout-footer');
        if (!bar) return ['没有状态栏'];
        const br = bar.getBoundingClientRect();
        const out: string[] = [];
        bar.querySelectorAll(':scope > .ant-space').forEach((g) => {
          const gr = g.getBoundingClientRect();
          g.querySelectorAll(':scope > .ant-space-item').forEach((el) => {
            const s = getComputedStyle(el);
            if (s.display === 'none') return;
            const b = el.getBoundingClientRect();
            if (b.width < 1) return;
            for (const [edge, via] of [[gr, '组'], [br, '行']] as const) {
              if (b.right > edge.right + 0.5 && b.left < edge.right - 0.5) {
                out.push(`「${(el.textContent || '').trim().slice(0, 12)}」相对${via}露${Math.round(edge.right - b.left)}/${Math.round(b.width)}px`);
              }
            }
            if (b.bottom > br.bottom + 0.5 || b.top < br.top - 0.5) {
              out.push(`「${(el.textContent || '').trim().slice(0, 12)}」纵向越出 ${Math.round(br.height)}px 行`);
            }
          });
        });
        return out;
      });
      if (bad.length) offenders.push(`${width}px: ${bad.join('、')}`);
    }
    expect(offenders, `状态栏出现半截项的宽度档：\n${offenders.join('\n')}`).toEqual([]);
  });
});

/**
 * 编辑区第二行只有 32px 高、且页头那组是 overflow:hidden：
 * 内容比行宽/比行高就会**静默裁掉**（不报错、不滚动，只是看不见）。
 * 孵化页把整条页头桥进这里之后，这是它唯一的失败模式，所以单独量一条。
 */
async function expectRowFitsItsContent(page: Page) {
  const bad = await page.evaluate(() => {
    const row = document.querySelector('.ds-editor-breadcrumb');
    if (!row) return ['没有编辑区第二行'];
    const r = row.getBoundingClientRect();
    const out: string[] = [];
    if (row.scrollWidth > Math.ceil(r.width) + 1) {
      out.push(`横向溢出：内容 ${row.scrollWidth}px > 行宽 ${Math.round(r.width)}px，右侧会被切掉`);
    }
    row.querySelectorAll<HTMLElement>('button').forEach((b) => {
      const br = b.getBoundingClientRect();
      if (br.height === 0) return;
      if (br.bottom > r.bottom + 0.5 || br.top < r.top - 0.5) {
        const name = b.getAttribute('aria-label') || b.innerText.trim().slice(0, 8) || 'button';
        out.push(`${name} 越出行盒 top=${br.top.toFixed(1)} bottom=${br.bottom.toFixed(1)}（行 ${r.top.toFixed(1)}–${r.bottom.toFixed(1)}）`);
      }
    });
    return out;
  });
  expect(bad, `编辑区第二行内容放不下：${bad.join('；')}`).toEqual([]);
}

/**
 * 顶栏几何守卫：头部只有 35px 高，任何按钮或数字角标越出这个盒子就会被窗口上沿切掉，
 * 而且往往只在特定数据量下才现形（实测「灵感暂存箱」角标 top=-2.9 被切；
 * 下载角标只在真有下载任务时才渲染，肉眼平时根本看不到）。
 * 所以不能靠"我看一眼"，要每条路由都量一次。
 */
async function expectTopbarGeometry(page: Page) {
  const bad = await page.evaluate(() => {
    const header = document.querySelector('header');
    if (!header) return ['没有 <header>'];
    const h = header.getBoundingClientRect();
    const out: string[] = [];
    header.querySelectorAll('button, .ant-badge-count, sup').forEach((el) => {
      const s = getComputedStyle(el);
      if (s.display === 'none' || s.visibility === 'hidden') return;
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) return;
      const name =
        el.getAttribute('aria-label') || (el.className || '').toString().split(' ')[0] || el.tagName.toLowerCase();
      if (r.top < h.top - 0.5 || r.bottom > h.bottom + 0.5) {
        out.push(`${name} 越界 top=${r.top.toFixed(1)} bottom=${r.bottom.toFixed(1)}（头部 ${h.top.toFixed(1)}–${h.bottom.toFixed(1)}）`);
      }
    });
    // 同排按钮的**垂直中心**必须对齐（±1px）。刻意不查高度是否相等：
    // 最右的 AI 头像是 .ds-ai-avatar（30px），比图标按钮小 2px 是设计意图，
    // 但它中心仍须落在同一条线上；「下载管理」当初就是被 Badge 的 inline span 拉高 2.8px 才现形的。
    const hCenter = h.top + h.height / 2;
    header.querySelectorAll('button').forEach((b) => {
      const r = b.getBoundingClientRect();
      if (r.height === 0) return;
      const c = r.top + r.height / 2;
      if (Math.abs(c - hCenter) > 1) {
        const name = b.getAttribute('aria-label') || b.className.split(' ')[0] || 'button';
        out.push(`${name} 垂直中心偏 ${c > hCenter ? '+' : ''}${(c - hCenter).toFixed(1)}px（中心 ${c.toFixed(1)}，头部中心 ${hCenter.toFixed(1)}）`);
      }
    });
    return out;
  });
  expect(bad, `顶栏几何缺陷：${bad.join('；')}`).toEqual([]);
}

test.describe('壳层路由冒烟', () => {  // 一条一用例：整批循环会在第一个失败处停下，只能看到一个问题；
  // 拆开后一次跑完就能拿到「哪些页面的名字是错的」全量清单。
  for (const c of STATIC_CASES) {
    test(c.path, async ({ page }) =>
      visitAndCheck(page, c.path, c.crumb, c.claimsRow, c.unowned, c.objectKind));
  }

  for (const c of PARAM_CASES) {
    test(c.path, async ({ page, request }) => {
      if (c.needs === 'project') {
        const project = await openProjectFromSideBar(page);
        test.skip(!project, '侧栏里没有可打开的孵化项目，项目级地址无从验证');
        await visitAndCheck(page, c.path.replace('{project}', project!), c.crumb, c.claimsRow, undefined, c.objectKind);
        // 项目级页面最坏的假绿：id 不在本地库里，页面渲染的是「孵化项目不存在」错误态
        await expect(page.locator('main')).not.toContainText('孵化项目不存在');
        // 三列同高的页面：滚动必须归中间栏
        await expectOnlyMiddleColumnScrolls(page);
        return;
      }
      const novel = await firstNovelId(request);
      test.skip(!novel, '后端没有作品，无法构造真实地址');
      await visitAndCheck(page, c.path.replace('{novel}', novel!), c.crumb, c.claimsRow, undefined, c.objectKind);
    });
  }
});

test.describe('旧地址重定向仍生效', () => {
  // 加了 path:* 兜底之后，这些 Navigate 条目必须还在它们前面命中，
  // 否则历史链接会从「跳到新页」静默变成「404」。
  /* T-412：/agent 不再是产品页面。
     T-053（git 2720657）已按用户裁定「DSH 不需要这页」整页删除「Agent 状态与设置」(-1866 行)，
     它的能力现在在 设置 › 智能体安全与权限（/settings?tab=agent_security）。
     于是它从 STATIC_CASES（当页面测）搬到本表（当旧书签测）：
     钉两件事 —— ① 旧地址仍把人送到现地址，不落 404；② 落点真有归属（侧栏恰好 1 个激活项 + 面包屑写「系统设置」）。
     缺 ② 的话「重定向成功」也可能是把人送进一个没人认领的页面。

     另一处坑（本轮实测）：旧写法 ['/settings/agent', /\/agent$/] 是**假绿** ——
     URL 停在 /settings/agent，正则 /\/agent$/ 照样命中末尾的 "/agent"。
     所以落点必须写全：带 ?tab=agent_security。 */
  const REDIRECTS: Array<{ from: string; to: RegExp; crumb?: string }> = [
    { from: '/agent', to: /\/settings\?tab=agent_security$/, crumb: '系统设置' },
    { from: '/settings/agent', to: /\/settings\?tab=agent_security$/, crumb: '系统设置' },
    { from: '/settings/ai-assistant', to: /\/settings\?tab=agent_security$/, crumb: '系统设置' },
    // 健康诊断与 Obsidian 已从"独立页 + Settings 内嵌同一组件"收成一处：
    // 独立地址保留为重定向，落进 Settings 的对应标签页
    { from: '/settings/health', to: /\?tab=health$/ },
    { from: '/settings/obsidian', to: /\?tab=obsidian$/ },
    { from: '/trope-library', to: /\/meme3$/ },
    { from: '/meme2', to: /\/meme3$/ },
    { from: '/meme2/work-fit', to: /\/meme3\/apply$/ },
    { from: '/meme2/incubation', to: /\/meme3\/incubation$/ },
  ];

  for (const { from, to, crumb } of REDIRECTS) {
    test(`${from} 落到新地址`, async ({ page }) => {
      await page.goto(from);
      // 重定向是客户端的 <Navigate>：整页冷编译时它要等 app 起来才跑，
      // 默认 5s 实测会抢跑（本轮 /meme2/work-fit 红过一次，URL 还停在原地址）。
      // 放宽的只是"等它落地"，重定向真断了 30s 后照样红。
      await expect(page).toHaveURL(to, { timeout: MOUNT_TIMEOUT });
      if (!crumb) return;
      // 落点也有归属：恰 1 个激活项 + 面包屑写得出页面名。
      // 这一半是 T-412 加的 —— 「URL 对了」不等于「用户知道自己在哪」。
      const panelRows = page.getByRole('navigation', { name: '活动项' });
      await expect(panelRows.locator('[aria-current="page"]')).toHaveCount(1, {
        timeout: MOUNT_TIMEOUT,
      });
      await expect(page.locator('.ds-editor-breadcrumb .ds-breadcrumb-current')).toHaveText(crumb);
    });
  }

  test('/chapters/:id/tools 缺省时落到人物关系', async ({ page, request }) => {
    const novel = await firstNovelId(request);
    test.skip(!novel, '后端没有作品');
    await page.goto(`/chapters/${novel}/tools`);
    await expect(page).toHaveURL(/\/tools\/graph$/);
  });
});

/**
 * 窄窗口下壳的 chrome 行不许换行（纵向几何专项）。
 *
 * 为什么单独按宽度扫一遍：状态栏/面包屑行的内容量取决于数据（模型名长短、有没有开章节、
 * 项目名长短），所以在 1280 宽看着好的一条地址，放到 1100 宽可能就折行。
 * 折出来的第二行不会被行盒裁掉（overflow:visible），而是加进 document 高度
 * → 用户看到的症状是「整页上下滚，而不是只有中间栏滚」。
 */
/**
 * 状态栏实测满配需要 847px（左组 669 + 间距 20 + 右组 158），所以 820 这一档
 * 是专门用来踩「放不下」的：AI 面板拖宽时状态栏的可用宽度会跟着变小
 * （Footer 在带 marginRight 的那层 Layout 里），窄视口是它的等价复现。
 */
const WIDTHS = [1440, 1280, 1100, 980, 820];

test.describe('窄窗口 chrome 行纵向几何', () => {
  for (const width of WIDTHS) {
    test(`书架 @${width}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 800 });
      await page.goto('/');
      await expect(page.locator('main').locator('button,.ant-card').first()).toBeVisible({ timeout: MOUNT_TIMEOUT });
      await expectShellStacksUp(page);
    });

    test(`章节编辑器 @${width}`, async ({ page, request }) => {
      const novel = await firstNovelId(request);
      test.skip(!novel, '后端没有作品');
      await page.setViewportSize({ width, height: 800 });
      await page.goto(`/chapters/${novel}`);
      await expect(page.locator('main').locator('button,.ant-card').first()).toBeVisible({ timeout: MOUNT_TIMEOUT });
      await expectShellStacksUp(page);
    });

    test(`孵化工作台 @${width}`, async ({ page }) => {
      const project = await openProjectFromSideBar(page);
      test.skip(!project, '侧栏里没有可打开的孵化项目');
      await page.setViewportSize({ width, height: 800 });
      await page.goto(`/incubate/${project}/workspace`);
      await expect(page.locator('.ds-editor-breadcrumb')).toContainText('返回书架', { timeout: MOUNT_TIMEOUT });
      await expectShellStacksUp(page);
      await expectOnlyMiddleColumnScrolls(page);
    });
  }
});

/**
 * 扫榜信号诚实性（2026-10-02 端到端审计后加的守卫）
 *
 * 修之前实测到的三件事，全部是界面在对用户说谎：
 * - 库里 2222 行 heat 恒 0 → 每张卡显示"0在读"，看起来像"没人读"，
 *   真相是快通道把接口的 read_count 字段整个丢了；
 * - status 三元式比对的是后端从不发的"完本" → 2220 本"已完结"全显示成"连载中"；
 * - lastSyncTime 由前端 new Date() 写 → 3 天前的 json 兜底快照也报"刚刚更新"。
 *
 * 判据全部拿**后端响应原文**对照界面文字，因此不依赖具体数值：
 * 番茄当天给什么就是什么，站点限流导致空榜时这些断言同样成立。
 */
test.describe('扫榜信号不许说谎', () => {
  test('头部时间/在读为 0/完结状态，三处都必须与后端回报一致', async ({ page }) => {
    // 必须只认"榜单数据"那一条响应：/api/v1/ranking/fanqie/categories 也匹配
    // 前缀，它的响应体里没有 dataAsOf，拿它当对照会把界面对的时间判成"后端没说"
    // （第一次跑就是这么假红的）。用响应体里有 books 数组来锁定正确的那一条。
    const respPromise = page.waitForResponse(
      async (r) => {
        if (new URL(r.url()).pathname !== '/api/v1/ranking/fanqie') return false;
        if (r.status() !== 200) return false;
        try {
          const j: any = await r.json();
          return Array.isArray(j?.books);
        } catch {
          return false;
        }
      },
      { timeout: MOUNT_TIMEOUT },
    );
    await page.goto('/market');
    const body: any = await (await respPromise).json();
    const books: any[] = Array.isArray(body?.books) ? body.books : [];

    // ① 数据时间：后端说了具体时间，界面就不许出现"时间未知"；
    //    后端说不清（json 兜底/老版本没这个字段）就必须明说未知，而不是"刚刚"
    const header = page.locator('text=/更新[:：]/');
    await expect(header.first()).toBeVisible({ timeout: MOUNT_TIMEOUT });
    const headerText = await header.first().innerText();
    if (typeof body?.dataAsOf === 'string' && body.dataAsOf) {
      expect(headerText, `后端给了 dataAsOf=${body.dataAsOf}，头部却显示"${headerText.trim()}"`)
        .not.toMatch(/时间未知/);
    } else {
      expect(headerText, '后端没有回报数据时间，界面不许自己编一个"刚刚"')
        .toMatch(/时间未知/);
    }
    // 全局兜底：任何情况下都不允许出现被洗白的"刚刚"
    await expect(page.locator('text=/更新[:：]\\s*刚刚/')).toHaveCount(0);

    // ② 在读为 0 只能说"未取到"，不许冒充"零个人读"，也不许留一个光秃秃的 0
    const zeroHeat = books.filter((b) => !Number(b?.heat || 0));
    if (books.length && zeroHeat.length === 0) {
      await expect(page.locator('text=/0在读/')).toHaveCount(0);
    } else if (zeroHeat.length) {
      await expect(page.locator('text=未取到在读').first()).toBeVisible({ timeout: MOUNT_TIMEOUT });
    }

    // ③ 完结口径：后端回"已完结"的书，界面必须出现"已完结"
    const completed = books.filter((b) => b?.status === '已完结');
    if (completed.length) {
      await expect(page.locator('text=已完结').first()).toBeVisible({ timeout: MOUNT_TIMEOUT });
    }
  });
});
