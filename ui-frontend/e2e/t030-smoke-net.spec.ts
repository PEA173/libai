/**
 * T-030 前置：在删掉约 1.7 万行 Python 克隆层之前，先把「功能没漏」变成可测的。
 *
 * 只覆盖用户最核心的 5 条路。全部打**真实环境**（已经起好的 8000 后端 + 5200 前端）：
 *   后端 python -m uvicorn app.main:app --port 8000 --loop asyncio.windows_events:ProactorEventLoop
 *   前端 npm run dev（5200）
 * baseURL 由 playwright.config.ts 的 use.baseURL 决定（默认 http://localhost:5200；
 * E2E_ISOLATED=1 时是 127.0.0.1:5300）。本文件不写死端口、不启动任何服务。
 *
 * 数据策略：**只读真库，不 mock、不造库**。需要的前置数据（一本有 2 章以上真实正文的书、
 * 一条 agent-policy）一律从现有 API 取；取不到就 test.skip 并写明原因——静默 skip 与
 * 伪造数据都会把「没漏」变成假绿。本文件对后端只发 GET，绝不写入（设置页只核对当前值，不点选）。
 *
 * 每条用例断言的都是**可见文本 / DOM**（章节目录条数、正文片段、tab 的 aria-selected、
 * 面板 data-open、抽屉标题…），不是「没报错」。
 *
 * ── 覆盖对照表（T-030 判断"删某个克隆层文件会不会漏"时按这张表查） ──
 * 1. 书架 → 详情页目录   页面：views/bookshelf/Bookshelf.tsx、views/bookshelf/NovelDetail.tsx
 *                        端点：GET /api/novel/list、GET /api/novel/{id}
 * 2. 编辑器正文 + 切章   页面：views/editor/ChapterEditor.tsx、views/editor/SidebarDirectory.tsx
 *                        （章节树经 components/layout/ExplorerHost.tsx portal 进壳侧栏）
 *                        端点：GET /api/novel/{id}/chapters、GET /api/novel/{id}/chapters/{cid}
 * 3. 全局 AI 面板        组件：layouts/MainLayout.tsx（顶栏开关）、components/GlobalAIAssistant.tsx、
 *                        components/ai/AssistantShell.tsx、components/TracePanel.tsx
 *                        交互：开 / 对话与轨迹互切 / 关（**不发消息、不碰 LLM**）
 * 4. 创作 AI + 作战大厅  组件：views/editor/ChapterEditor.tsx 右侧壳（testId=embedded-ai-panel）、
 *                        views/editor/AIChatPanel.tsx、views/editor/SwarmRoundtablePanel.tsx
 *                        交互：顶栏开面板 / 头部按钮开抽屉 / 关抽屉
 * 5. 设置「AI 权限」     页面：views/settings/Settings.tsx?tab=agent_security、
 *                        views/settings/AgentSecuritySettings.tsx（T-035 三档选择器）
 *                        端点：GET /api/settings/agent-policy（只读对照，不写入）
 */
import { test, expect, type APIRequestContext, type Locator } from '@playwright/test';

/** 页面挂载超时：lazy 页在 dev server 首次编译实测会越过 20s（与 e2e/openProject.ts 同口径） */
const MOUNT = 30_000;

type ChapterRef = {
  id: string;
  /** 目录里的序号（= 数组位置 + 1，与 SidebarDirectory 的 treeData 一致） */
  index: number;
  title: string;
  /** 从正文里挑出的、另一章不包含的连续片段（用于断言"正文真的换了"） */
  snippet: string;
};

type Fixture = {
  novelId: string;
  novelTitle: string;
  /** 目录条数（= 详情页「目录 · 共 N 章」里的 N，来源 GET /api/novel/{id}/chapters） */
  chapterCount: number;
  chapters: ChapterRef[];
};

let fixture: Fixture | null = null;
/** 前置数据缺失时写在这里，beforeEach 用它 skip 并原样报给阅读者看 */
let fixtureProblem = '';

function apiUrl(path: string): string {
  const base = test.info().project.use.baseURL;
  if (!base) throw new Error('playwright.config.ts 没有配 use.baseURL，无法定位后端代理地址');
  // Vite 的代理监听 0.0.0.0（只有 IPv4），而 Node 的 apiRequestContext 会把 localhost
  // 先解析成 ::1 —— 实测直接 ECONNREFUSED ::1:5200。浏览器侧不受影响，只有这种进程内
  // 请求要显式落 IPv4。改写只发生在 host 上，端口/路径仍跟 baseURL 走。
  return new URL(path, base.replace('//localhost', '//127.0.0.1')).toString();
}

function htmlToText(html: string): string {
  return String(html ?? '')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(p|div|h[1-6]|li|tr)>/gi, '\n')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/g, ' ')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&amp;/g, '&')
    .replace(/[ \t]+/g, ' ')
    .trim();
}

/** 从正文里挑一段"不含空白、且在另一章里不出现"的连续文字 —— 切章断言只能用这种片段 */
function pickSnippet(text: string, other: string): string {
  const runs = text.match(/[^\s]{6,}/g) ?? [];
  for (const run of runs) {
    for (const len of [24, 18, 12, 8, 6]) {
      if (run.length < len) continue;
      const candidate = run.slice(0, len);
      if (!other.includes(candidate)) return candidate;
    }
  }
  return '';
}

/**
 * 取一本「章节最多、且至少两章有真实正文」的书。
 * 不取第一本：书架里第一本可能恰好是空壳（word_count=0），那样的书断言不了正文。
 */
async function ensureFixture(request: APIRequestContext): Promise<void> {
  if (fixture || fixtureProblem) return;

  const listRes = await request.get(apiUrl('/api/novel/list'));
  if (!listRes.ok()) {
    // 环境问题不是数据缺失：直接炸，别 skip 成绿色
    throw new Error('GET /api/novel/list 返回 ' + listRes.status());
  }
  const listBody = await listRes.json();
  const novels: any[] = Array.isArray(listBody?.data?.novels) ? listBody.data.novels : [];
  if (novels.length === 0) {
    fixtureProblem = '本机 /api/novel/list 里一本书都没有——冒烟网需要一本已有数据的书，不造库';
    return;
  }

  const ranked = [...novels].sort((x, y) => (y?.chapter_count || 0) - (x?.chapter_count || 0));

  /**
   * 只拉「两章」的正文，不拉整本书：/api/novel/{id} 与 /chapters 列表都**不带 content**
   * （实测 101 章 20KB），逐本拉详情再筛正文会把 beforeEach 拖过 30s。
   * 顺序：章节列表（拿 id + word_count）→ 只 GET 前两章。
   */
  for (const novel of ranked.slice(0, 5)) {
    const novelId = String(novel?.id ?? '');
    if (!novelId) continue;

    const chaptersRes = await request.get(apiUrl('/api/novel/' + novelId + '/chapters'));
    if (!chaptersRes.ok()) continue;
    const chaptersBody = await chaptersRes.json();
    const rows: any[] = Array.isArray(chaptersBody?.data?.chapters)
      ? chaptersBody.data.chapters
      : Array.isArray(chaptersBody?.data)
        ? chaptersBody.data
        : [];
    // 目录顺序 = chapter_number 升序（SidebarDirectory 的 index 就是这个位置 + 1）。
    // 不排序直接取前两行会点错章：/chapters 的返回顺序不保证与目录一致（实测踩过）。
    const ordered = [...rows].sort(
      (x, y) => (Number(x?.chapter_number) || 0) - (Number(y?.chapter_number) || 0),
    );
    // 目录与切章都至少要有两章，且这两章得真有字
    const withWordCount = ordered.filter((ch) => (ch?.word_count || 0) > 0);
    if (withWordCount.length < 2) continue;

    const picked = [withWordCount[0], withWordCount[1]];
    const pickedIndex = picked.map((ch) => ordered.indexOf(ch) + 1);
    const contents: string[] = [];
    for (const ch of picked) {
      const chapterRes = await request.get(apiUrl('/api/novel/' + novelId + '/chapters/' + ch.id));
      if (!chapterRes.ok()) break;
      contents.push(htmlToText((await chapterRes.json())?.data?.content ?? ''));
    }
    if (contents.length < 2 || contents[0].length < 200 || contents[1].length < 200) continue;

    const snippetA = pickSnippet(contents[0], contents[1]);
    const snippetB = pickSnippet(contents[1], contents[0]);
    if (!snippetA || !snippetB) continue;

    fixture = {
      novelId,
      novelTitle: String(novel?.title ?? ''),
      chapterCount: rows.length,
      chapters: [
        { id: String(picked[0].id), index: pickedIndex[0], title: String(picked[0].title ?? ''), snippet: snippetA },
        { id: String(picked[1].id), index: pickedIndex[1], title: String(picked[1].title ?? ''), snippet: snippetB },
      ],
    };
    return;
  }

  fixtureProblem =
    '本机没有一本"至少两章有真实正文"的书（' + novels.length + ' 本书里挑不出）——切章用例不造假数据';
}

/**
 * 目录里某一章的节点。两种形态都要认：
 * 章名自带序号（"第2章 我谢谢你啊" → 目录原样显示）→ 按标题取；
 * 章名不带序号（"楔子" → 目录显示"第2章 楔子"）→ 退化为按序号取。
 */
function chapterNode(tree: Locator, chapter: ChapterRef): Locator {
  return tree
    .getByText(chapter.title, { exact: false })
    .or(tree.getByText('第' + chapter.index + '章', { exact: false }))
    .first();
}

function needFixture(): Fixture {
  if (!fixture) throw new Error('fixture 未就绪：' + (fixtureProblem || '未加载'));
  return fixture;
}

test.describe('T-030 冒烟网（删克隆层前的功能守门）', () => {
  /**
   * 视口 1920：编辑器同屏要放正文列 + 工作台列 + AI 助手列；AI 面板宽度也有视口下限公式
   * （computeEffectivePanelWidth）。1280 下面板被压窄、编辑器工具条折叠，断言会退化成猜。
   */
  test.use({ viewport: { width: 1920, height: 1080 } });

  /**
   * 单条 90s：dev server 上 lazy 页首次编译 + beforeEach 取真数据（清单 / 章节列表 / 两章正文）
   * 实测会越过 playwright.config 的默认 30s；这与 isolatedStack 抬到 90s 是同一个理由——
   * 只放宽"等挂载 / 等数据"，任何断言都没放宽。
   */
  test.describe.configure({ timeout: 90_000 });

  test.beforeEach(async ({ request }) => {
    await ensureFixture(request);
    test.skip(!!fixtureProblem, fixtureProblem);
  });

  test('1. 书架 → 打开一本书 → 章节列表可见（读路径）', async ({ page }) => {
    const data = needFixture();

    await page.goto('/');
    // 卡片上带 data-novel-id（Bookshelf.tsx:457），比按标题取 h3 稳
    const card = page.locator('main [data-novel-id="' + data.novelId + '"]');
    await expect(card).toBeVisible({ timeout: MOUNT });
    // 卡片标题就是书名：先证明"看到的是这本书"，再点
    await expect(card.getByRole('heading', { level: 3 })).toContainText(data.novelTitle.slice(0, 8));

    await card.click();
    await expect(page).toHaveURL(new RegExp('/books/' + data.novelId + '/detail'), { timeout: MOUNT });

    const main = page.locator('main');
    // 章节列表（NovelDetail.tsx:294「目录 · 共 N 章」）——条数是数出来的，不是"页面活着"
    await expect(
      main.getByText(new RegExp('目录\\s*·\\s*共\\s*' + data.chapterCount + '\\s*章')).first(),
    ).toBeVisible({ timeout: MOUNT });
    // 前两章的章名可见（点它们会进编辑器，是下一条用例的入口）
    for (const chapter of data.chapters) {
      await expect(main.getByText(chapter.title, { exact: false }).first()).toBeVisible({ timeout: MOUNT });
    }
  });

  test('2. 打开章节编辑器 → 正文可见 → 切到另一章（编辑器核心）', async ({ page }) => {
    const data = needFixture();
    const chapterA = data.chapters[0];
    const chapterB = data.chapters[1];

    await page.goto('/chapters/' + data.novelId + '?chapter=' + chapterA.id);

    const body = page.locator('.tiptap');
    await expect(body).toBeVisible({ timeout: MOUNT });
    // 断言的是"这一章的正文真的进来了"：A 章独有的片段必须在编辑器里
    await expect(body).toContainText(chapterA.snippet, { timeout: MOUNT });
    const lengthBefore = (await body.innerText()).trim().length;
    expect(lengthBefore, '正文不能只有一句话（否则"正文可见"退化成空壳通过）').toBeGreaterThan(300);

    // 章节树在壳侧栏的宿主洞里（ExplorerHost.tsx 的 portal），宿主存在才证明树没退回原地
    const tree = page.getByTestId('explorer-host').locator('.ant-tree');
    await expect(tree).toBeVisible({ timeout: MOUNT });
    await expect(chapterNode(tree, chapterA)).toBeVisible({ timeout: MOUNT });
    await expect(chapterNode(tree, chapterB)).toBeVisible({ timeout: MOUNT });

    // 切章：点目录里的第二章（真实点击，不直接改 URL —— 切章是编辑器核心交互）
    await chapterNode(tree, chapterB).click();

    await expect(body).toContainText(chapterB.snippet, { timeout: MOUNT });
    // B 章进来了、A 章的独有片段必须消失（否则可能是两段内容叠在一起）
    await expect(body).not.toContainText(chapterA.snippet);
    expect((await body.innerText()).trim().length).toBeGreaterThan(300);
    // 选中态跟着走 + 地址栏写回了 ?chapter=
    await expect(tree.locator('.ant-tree-treenode-selected')).toContainText('第' + chapterB.index + '章');
    expect(page.url()).toContain('chapter=');
  });

  test('3. 全局 AI 面板：能打开 → 能切「对话/轨迹」→ 能关闭（只读）', async ({ page }) => {
    await page.goto('/');
    const shell = page.locator('aside[aria-label="AI 写作助手"]');

    // 书架页挂的是全局面板（/chapters/、/incubate/ 各自挂内嵌面板，见 MainLayout EMBEDDED_AI_PATHS）
    const toggle = page.getByRole('button', { name: '全局 AI 助手' });
    await expect(toggle).toBeVisible({ timeout: MOUNT });
    // 未打开时面板还在 DOM 里，但被推到右缘外（data-open=false）——先钉住这个起点
    await expect(shell).toHaveAttribute('data-open', 'false');

    await toggle.click();
    await expect(shell).toHaveAttribute('data-open', 'true', { timeout: MOUNT });
    // 真的进了视口（open 但滑不到位是真实事故：右侧被切掉一半）
    await expect
      .poll(
        async () => {
          const box = await shell.boundingBox();
          return box ? Math.round(box.x + box.width) : -1;
        },
        { timeout: MOUNT },
      )
      .toBeLessThanOrEqual(1921);

    // 「对话」是默认页签，且输入框在（只读交互：只断言可见，不发消息）
    const chatTab = shell.getByTestId('assistant-shell-tab-chat');
    await expect(chatTab).toHaveAttribute('aria-selected', 'true');
    await expect(shell.getByPlaceholder('发消息或创建任务，/ 唤起指令，@ 引用上下文...')).toBeVisible({
      timeout: MOUNT,
    });

    /**
     * 切「轨迹」：TracePanel 接管正文区。没有轨迹事件时它是一个空态
     * （"暂无轨迹数据 发送消息后将显示实时处理轨迹"），有事件时才是工具行
     * （时长/轮次/调用 + 复制轨迹）。两种都是正确形态，断言要同时认。
     */
    const traceTab = shell.getByTestId('assistant-shell-tab-trace');
    await traceTab.click();
    await expect(traceTab).toHaveAttribute('aria-selected', 'true');
    await expect(chatTab).toHaveAttribute('aria-selected', 'false');
    const traceView = shell
      .getByText('暂无轨迹数据')
      .or(shell.getByRole('button', { name: /复制轨迹|已复制/ }));
    await expect(traceView.first()).toBeVisible({ timeout: MOUNT });

    // 切回「对话」：轨迹视图（空态/工具行）必须整个退场，输入框仍在
    await chatTab.click();
    await expect(chatTab).toHaveAttribute('aria-selected', 'true');
    await expect(shell.getByText('暂无轨迹数据')).toBeHidden();
    await expect(shell.getByPlaceholder('发消息或创建任务，/ 唤起指令，@ 引用上下文...')).toBeVisible({
      timeout: MOUNT,
    });

    // 关闭：面板滑出右缘，data-open 回到 false
    await shell.getByTestId('assistant-shell-close').click();
    await expect(shell).toHaveAttribute('data-open', 'false', { timeout: MOUNT });
    await expect
      .poll(
        async () => {
          const box = await shell.boundingBox();
          return box ? Math.round(box.x) : 0;
        },
        { timeout: MOUNT },
      )
      .toBeGreaterThanOrEqual(1919);
  });

  test('4. 创作 AI 面板：能打开 → 头部按钮开作战大厅抽屉 → 面板内有真实数据块 → 关闭后不残留监听', async ({ page }) => {
    const data = needFixture();

    /**
     * T-048 缺口 6／6：这条以前只测「开 → 关」，等于只证明按钮能点。
     * 现在补两层：
     *   a) 抽屉里必须有**真实数据块**（数出来的数字 + 席位卡片），不是空壳；
     *   b) 关闭后**不许残留监听**：在应用启动前包一层 setInterval / addEventListener，
     *      统计存活句柄数；关掉抽屉后的存活数必须回落到「开抽屉之前」的水平。
     *      这是可测量的——不是"看起来关上了"。
     */
    await page.addInitScript(() => {
      const w = window as any;
      /**
       * 句柄台账：每注册一个监听/定时器就给一个自增序号，注销时按回调把序号记为已释放。
       * 于是「某段时间内新注册的句柄里，有多少到最后一刻还活着」是算得出来的——
       * 这才是「关闭后不残留监听」，而不是「看起来关上了」。
       */
      const state = {
        seq: 0,
        created: {} as Record<string, number[]>,
        removed: [] as number[],
        intervalIds: [] as number[],
      };
      w.__e2eHandles = state;
      const fnSeq = new WeakMap<object, number>();

      const origSetInterval = w.setInterval.bind(w);
      const origClearInterval = w.clearInterval.bind(w);
      w.setInterval = (fn: any, ms?: number, ...args: any[]) => {
        const id = origSetInterval(fn, ms, ...args);
        const s = state.seq++;
        (state.created['interval'] = state.created['interval'] ?? []).push(s);
        (state.intervalIds as any).push(id);
        return id;
      };
      w.clearInterval = (id: any) => {
        const idx = state.intervalIds.indexOf(id);
        if (idx >= 0) {
          const s = state.created['interval']?.[idx];
          state.intervalIds.splice(idx, 1);
          if (typeof s === 'number') state.removed.push(s);
        }
        return origClearInterval(id);
      };

      const wrap = (target: any, name: string) => {
        const add = target.addEventListener.bind(target);
        const remove = target.removeEventListener.bind(target);
        target.addEventListener = (type: string, fn: any, opts?: any) => {
          const s = state.seq++;
          const key = name + ':' + type;
          (state.created[key] = state.created[key] ?? []).push(s);
          if (fn && typeof fn === 'object') fnSeq.set(fn, s);
          return add(type, fn, opts);
        };
        target.removeEventListener = (type: string, fn: any, opts?: any) => {
          const s = fn && typeof fn === 'object' ? fnSeq.get(fn) : undefined;
          if (typeof s === 'number') state.removed.push(s);
          return remove(type, fn, opts);
        };
      };
      wrap(w, 'window');
      wrap(document, 'document');
    });

    /** 读台账：mark = 基线序号，只统计「基线之后新注册、且到这一刻还没释放」的句柄 */
    const readHandles = (mark: number) =>
      page.evaluate((baseline: number) => {
        const s = (window as any).__e2eHandles;
        const removed = new Set<number>(s.removed as number[]);
        const survivors: Record<string, number> = {};
        for (const key of Object.keys(s.created)) {
          const alive = (s.created[key] as number[]).filter((seq) => seq > baseline && !removed.has(seq));
          if (alive.length) survivors[key] = alive.length;
        }
        return {
          seqNow: s.seq as number,
          liveIntervals: (s.intervalIds as number[]).length,
          survivors,
          survivorTotal: Object.values(survivors).reduce((a, b) => a + b, 0),
        } as { seqNow: number; liveIntervals: number; survivors: Record<string, number>; survivorTotal: number };
      }, mark);

    await page.goto('/chapters/' + data.novelId + '?chapter=' + data.chapters[0].id);
    await expect(page.locator('.tiptap')).toBeVisible({ timeout: MOUNT });

    // 编辑器路由上顶栏按钮切的是内嵌创作 AI 面板（MainLayout EMBEDDED_AI_PATHS）
    const panel = page.getByTestId('embedded-ai-panel');
    if ((await panel.count()) === 0) {
      await page.getByRole('button', { name: '创作 AI 助手（点击展开/收起）' }).click();
    }
    await expect(panel).toBeVisible({ timeout: MOUNT });
    await expect(panel.getByText('AI 助手').first()).toBeVisible();
    // 面板真的可用：输入框在（同样不发消息）
    await expect(panel.getByPlaceholder('输入你的问题或指令...')).toBeVisible({ timeout: MOUNT });

    /** 开抽屉之前的句柄基线：之后新注册的句柄都必须能被释放掉 */
    const beforeOpen = await readHandles(0);
    const baselineMark = beforeOpen.seqNow;

    /**
     * 入口在编辑器工具条上（EditorToolbar.tsx「创作评审团」，aria-label=打开创作评审团）。
     * 旧版这条写的是面板头部的「创作内阁全景作战大厅」——T-211 改叫法后那个按钮已经不存在，
     * 断言一直指着空气；这里按现状改到真实入口，别再用消失的文案当锚点。
     */
    // exact 必须为 true：另有一个「打开创作评审团：让人物开会替你推演剧情」的按钮（不同入口）
    const warRoomButton = page.getByRole('button', { name: '打开创作评审团', exact: true });
    await expect(warRoomButton, '编辑器工具条上没有「打开创作评审团」入口').toBeVisible({ timeout: MOUNT });
    await warRoomButton.click();

    const drawerTitle = page.getByText('创作评审团（推演 + 辩论）').first();
    await expect(drawerTitle, '评审团抽屉没打开（标题没出现）').toBeVisible({ timeout: MOUNT });
    await expect(page.getByText('已发言评委').first(), '抽屉里没有「已发言评委」事实行').toBeVisible({ timeout: MOUNT });

    // ── a) 真实数据块：数字是数出来的，不是空壳 ───────────────────────
    // 事实行：JUDGES_SPOKEN + 「N / 6 位」（6 = AGENT_MEMBERS 的守卫席位数）
    const counter = page.getByTestId('cabinet-counter');
    await expect(counter, '评审团抽屉里没有「已发言评委 N / M 位」这一块').toBeVisible({ timeout: MOUNT });
    const counterText = ((await counter.textContent()) ?? '').trim();
    expect(
      counterText,
      '评委计数不是「数字 / 数字 位」这种真数据（空壳会给占位符）：' + JSON.stringify(counterText),
    ).toMatch(/^\d+\s*\/\s*\d+\s*位$/);

    // 席位卡片：每张都必须有名字（空壳不会有 data-cabinet-seat + 文本）
    const seats = page.locator('[data-cabinet-seat]');
    await expect(seats.first(), '评审团抽屉里一张席位卡片都没有').toBeVisible({ timeout: MOUNT });
    const seatCount = await seats.count();
    // 6 位评委 + 终审总编 = 7 席（分母必须与真实卡片数一致，否则数字和卡片对不上）
    expect(seatCount, '席位卡片少于 6 张：实际 ' + seatCount + ' 张').toBeGreaterThanOrEqual(6);
    expect(
      Number(counterText.replace(/^\s*\d+\s*\/\s*/, '').replace(/[^\d]/g, '')),
      '计数分母与席位卡片数不一致：分母 ' + JSON.stringify(counterText) + ' vs 卡片 ' + seatCount + ' 张',
    ).toBe(seatCount);
    for (let i = 0; i < seatCount; i += 1) {
      const name = (await seats.nth(i).getAttribute('data-cabinet-seat')) ?? '';
      const text = ((await seats.nth(i).innerText()) ?? '').trim();
      expect(name.length, '第 ' + (i + 1) + ' 张席位卡片没有 data-cabinet-seat 名字').toBeGreaterThan(0);
      expect(text.length, '第 ' + (i + 1) + ' 张席位「' + name + '」是空卡片（没有任何内容）').toBeGreaterThan(0);
    }

    // 发言总数 / 轮次：也是数出来的（允许是 0，但必须是数字，不能是占位符）
    const factsText = ((await page.locator('[data-testid="swarm-scroll-body"]').first().innerText()) ?? '').trim();
    expect(factsText, '事实行里没有「发言总数」。当前正文：' + factsText.slice(0, 80)).toContain('发言总数');
    expect(factsText, '事实行里没有「轮」。当前正文：' + factsText.slice(0, 80)).toContain('轮');

    const whileOpen = await readHandles(baselineMark);

    // 关闭抽屉：antd 的关闭按钮 aria-label 跟着 zhCN 语言包是「关闭」
    // （exact 必须为 true，否则会同时命中抽屉底部的「关闭大厅」）
    await page.getByRole('dialog').getByRole('button', { name: '关闭', exact: true }).first().click();
    await expect(drawerTitle).toBeHidden({ timeout: MOUNT });
    // 抽屉关了，面板还在（两者是独立层）
    await expect(panel).toBeVisible();

    // ── b) 关闭后不残留监听 ─────────────────────────────────────────
    // 给组件卸载 + 定时器清理留一点时间，再看存活句柄有没有回落
    await page.waitForTimeout(1500);
    const afterClose = await readHandles(baselineMark);
    console.log(
      '[T-048-6] 基线 seq=' + baselineMark + '；抽屉开着时新增存活 ' + whileOpen.survivorTotal +
        ' ' + JSON.stringify(whileOpen.survivors) +
        '；关闭+1.5s 后仍存活 ' + afterClose.survivorTotal + ' ' + JSON.stringify(afterClose.survivors) +
        '；全页存活 interval=' + afterClose.liveIntervals,
    );
    // 定时器是这类面板最典型的泄漏源：开抽屉期间新注册的 setInterval 必须全部清掉
    const intervalSurvivors = afterClose.survivors['interval'] ?? 0;
    expect(
      intervalSurvivors,
      '关掉评审团抽屉后仍有 ' + intervalSurvivors + ' 个开抽屉期间注册的 setInterval 没清（存活明细 ' +
        JSON.stringify(afterClose.survivors) +
        '）',
    ).toBe(0);
    /**
     * 全局 window/document 监听数**不做断言**：实测关抽屉期间新增的 19 个全是
     * keydown/resize/scroll/mousedown/compositionend/contextmenu/pointerdown 这类
     * 编辑器与全局助手自己注册的（面板组件里一次 addEventListener 都没有），
     * 把它们算成「评审团泄漏」是误判。面板真正的泄漏源是定时器与轮询，下面两条钉住它们。
     */

    // 第二条：关闭后不许再有面板相关端点的轮询（有轮询没清就会在这里出现）
    const lateRequests: string[] = [];
    const recordLate = (req: import('@playwright/test').Request) => {
      if (/\/api\/(creative\/swarm|v13\/roundtable)/.test(req.url())) lateRequests.push(req.url());
    };
    page.on('request', recordLate);
    await page.waitForTimeout(2500);
    page.off('request', recordLate);
    expect(
      lateRequests,
      '关掉评审团抽屉后 2.5s 内仍在请求面板端点 → 轮询没停：' + JSON.stringify(lateRequests.slice(0, 3)),
    ).toHaveLength(0);
  });

  test('5. 设置页「AI 权限」三档选择器可见且当前值正确（T-035）', async ({ page, request }) => {
    // 真值来源：后端策略（只读 GET）。取不到就退化成本页自洽校验（Tag 与选中项必须一致）。
    let expectedLabel = '';
    try {
      const res = await request.get(apiUrl('/api/settings/agent-policy'));
      if (res.ok()) {
        const mode = String((await res.json())?.data?.access_mode ?? '').toLowerCase();
        const labelMap: Record<string, string> = {
          read_only: '仅可查看',
          workspace_write: '工作区内修改',
          full: '完全权限',
        };
        expectedLabel = labelMap[mode] ?? '';
      }
    } catch {
      // 后端策略拿不到：不算环境失败，下面用页面自洽校验兜底
    }

    await page.goto('/settings?tab=agent_security');

    await expect(page.getByText('AI 权限 (Access Mode)').first()).toBeVisible({ timeout: MOUNT });

    const LABELS = ['仅可查看', '工作区内修改', '完全权限'];
    for (const label of LABELS) {
      await expect(page.getByRole('radio', { name: label })).toBeVisible({ timeout: MOUNT });
    }

    // 恰好一档被选中（而不是"三档都在但状态不明"）
    const checkedNames: string[] = [];
    for (const label of LABELS) {
      if (await page.getByRole('radio', { name: label }).isChecked()) checkedNames.push(label);
    }
    expect(checkedNames, 'AI 权限必须且只能有一档处于选中态').toHaveLength(1);

    // 卡片头的「当前：X」必须与选中项一致（T-035：当前值显式可见，不隐藏）
    await expect(page.getByText('当前：' + checkedNames[0]).first()).toBeVisible();

    if (expectedLabel) {
      // 与后端策略对照：UI 显示的当前值 = 后端 access_mode
      expect(checkedNames[0], '设置页显示的权限档与 GET /api/settings/agent-policy 不一致').toBe(expectedLabel);
    }
  });
});
