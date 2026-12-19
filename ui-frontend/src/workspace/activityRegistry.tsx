/* ========================================
 * activityRegistry — 活动栏 10 项（唯一声明处）
 *
 * 2026-10-04 新增「漫剧工坊」（第 8 项）：它是有后端路由与真表支撑的新业务入口，
 * 与被删掉的旧 /ai/comic 空壳无关。
 * 2026-10-04 又加「学习引擎」（第 9 项）：它此前被归位成书架抽屉（2026-09-30），
 * 用户明确要求**单独一个侧栏入口 + 独立页面**，不再从书架主页弹出面板。
 * 三屏（方法来源 / 方法卡 / 作品分析）里只有最后一屏跟着当前作品走，
 * 前两块本来就是全局库——这正是它不该寄生在书架的理由。
 * 2026-10-18 新增「封面创作」（第 10 项）：用户明确要求侧边栏/活动栏恢复独立入口与页面，
 * 封面创作拥有文生图/图生图/多比例/提示词导演等完整工作台，与技能管理解耦独立渲染。
 *
 * 规则（对齐 AGENTS.md「导航项禁止散落」）：
 * - 活动栏项不重复实现导航 UI，它只声明「我管哪些路由 + 我的侧栏画什么」
 * - itemIds 引用 navigationRegistry 的 id，由 EntriesView 同源渲染子入口，
 *   避免两处各写一份标题/图标
 * - activeView 由 URL 最长前缀匹配派生，不存 state
 *
 * 「质检」项已移除（2026-09-29）：它靠 ?view=quality 表达但没有路由承载，
 * runGuardCheck 零调用方，点了只进编辑器且侧栏恒空。守卫引擎（api/guard.py）
 * 仍在，等真正做质检面板时再回来登记，不留空壳。
 * 「创作工具」项已移除（2026-09-30）：活动栏顶部图标位置不适合且无作品时常驻置灰；
 * 8 个工具的入口改为面包屑行左组的文字按钮（WorkbenchToolbar.ToolNavLinks），
 * 随作品上下文出现，触发条件从「全局图标+置灰」变成「有作品才渲染」。
 * ======================================== */
import type { FilledIconName, IconName } from '@/design-system/icons';
import type { WorkspaceContext, WorkspaceKind } from './context';

export type SideViewKey =
  | 'novels'      // 正式作品列表
  | 'projects'    // 孵化项目列表
  | 'entries'     // 子入口列表
  /**
   * W0：本组不需要左侧工作区，内容区占满宽度（docs/改造执行方案.md §29.3）。
   *
   * 只有「该组侧栏对外没有信息量」时才允许用它 —— 注意 groups 里 entries 本身就是
   * 导航（如「模型与设置」组列模型/技能/插件/MCP/手机同步），把它设成 none 会直接
   * 断掉导航。翻牌前请逐组确认，不要批量改。
   */
  | 'none';
/* tree 档已删（T-408 · P2-2）：它挂在一个**显式空**的 provider 上
   （hooks/useWorkspaceTree 恒返回空数组，全仓没有任何活动组声明 tree），
   所以那一档的树永远为空、只会走空态引导——一个可点但永远没有内容的入口。
   按「能用的才展示」红线，整块（分支 + WorkspaceTreeHost + provider）一并删除，
   不给任何活动组留这个键：没有数据源就不许有这一档。
   将来真的要做树，先有 provider，再连同断言一起加回来。 */

/**
 * 左侧工作区面板的显隐声明（每个 activity 自己表态，**默认 show**，T-378 翻牌）。
 *
 * 翻牌理由（docs/audit/sidebar-parity.md S-01 / §4 A4）：本体把左侧栏当成**一条常驻的
 * 全局列**——点面板只换中间主区（ui-layout/service.ts:15-36），列自己不消失。
 * 我们原先「默认 hide」换来的是「点进封面/扫榜/漫剧 ⇒ 侧栏整条 return null」，
 * 用户只能按后退键（同一文件 104-107 记录的就是这次报障）。
 * 所以判据反过来：**不写就是出**，只有沉浸式画布页才显式声明 hide。
 *
 * 为什么不复用 D-19 的 W0（sideView: 'none'）当开关：W0 是「画什么」的槽位，不是「画不画」的开关。
 * ① 它是必填字段，改成 none 就把原本的内容一起删了，哪天要开回来还得凭记忆复原；
 * ② 它一轮只能覆盖整组，而「组内某几页要隐藏」是逐页判定的问题（那由 panelPaths 回答）。
 * 所以显隐另立一根轴：
 * - workspacePanel：只回答「这列要不要出」；
 * - sideView：出的时候画什么（列表 / 树 / 导航）；
 * - sideView: 'none'（W0）仍然等于 hide——那是显式声明，两个入口同结论。
 */
export type WorkspacePanel = 'show' | 'hide';

/**
 * 左栏正文的类型（T-368）：sideView 回答的是「画列表还是画树」，
 * 但它只认得出「作品/孵化/子入口」三种正文。设置页与素材页要画的都不是这三者
 * ——设置页画分区导航，素材页画来源分类导航——而它们的正文**不能复用别人的列表**。
 * 所以正文另立一根轴：
 * - panelKind: 'settings-nav' ⇒ components/layout/sidebarViews/SettingsNavView；
 * - panelKind: 'materials-nav' ⇒ components/layout/sidebarViews/MaterialsNavView；
 * - 不写 ⇒ 沿用 sideView（entries / tree / 列表）的老分派，行为不变。
 */
export type PanelKind = 'settings-nav' | 'materials-nav';

/* panelPaths 的语义见下面 interface 字段注释（前缀匹配）。 */
export interface ActivityItem {
  id: string;
  title: string;
  /** 线框图标：功能页标签（EditorTabRow）等引用处用这一份 */
  icon: IconName;
  /**
   * 一级入口的实心图标（T-429，用户拍板的 A+C-full）：
   * 主功能 = 实心 + 600 + 3px 竖条，子功能 = 线框 + 400。
   * 只有侧栏的面板行 / 折叠 rail 用它；标签栏继续用 icon——子功能不许变实心。
   */
  filledIcon: FilledIconName;
  /** top = 随当前上下文变化；bottom = 全局固定（VS Code 的账户/设置区） */
  zone: 'top' | 'bottom';
  sideView: SideViewKey;
  /**
   * 左侧工作区面板显不显示。**不写就是显示**（T-378 起默认 show），
   * 只有沉浸式画布页才显式写 hide。声明规则见上方 WorkspacePanel 注释；
   * 断言见 layouts/__tests__/workspacePanel.test.tsx 与 T-378 的常驻化用例。
   */
  workspacePanel?: WorkspacePanel;
  /** 左栏正文类型（T-368）；不写 = 沿用 sideView 分派，见 PanelKind 注释 */
  panelKind?: PanelKind;
  /** 左栏头部标题（不写就用本项 title）；导航面板的标题与活动项名不是一回事 */
  panelTitle?: string;
  /**
   * 面板出在哪些地址上（不写 = pathPrefixes 覆盖的整组页面都出）。
   *
   * **前缀匹配**（与 pathPrefixes 同一把尺子）：'/settings' 同时罩住
   * /settings/local-engine、/settings/mobile；'/meme3' 罩住 /meme3/meme/:id。
   * 为什么还要这一层：活动项按前缀聚组，但「整组都出面板」未必成立。
   * 反过来更要紧——**凡是左栏「功能」里列出来的页面，这里必须都罩住**，
   * 否则点进功能项左栏就地消失，用户只能按后退键（T-368 用户实测报障）。
   * 断言见 components/layout/__tests__/panelNavSections.test.tsx。
   */
  panelPaths?: string[];
  /** 本项管辖的路由前缀（可静态声明的那部分），最长者胜出决定 activeView */
  pathPrefixes: string[];
  /** 无条件导航目标（entries 型与列表型活动项）。与 resolvePath 二选一，本字段优先 */
  defaultPath?: string;
  /**
   * 需要从当前上下文算出目标的活动项用这个。
   * 它存在的唯一理由：activeView 只由 URL 派生，所以点击必须产生一次导航，
   * 否则侧栏切不过去。创作工具走真实路由 /chapters/:id/tools/:tool。
   */
  resolvePath?: (ctx: WorkspaceContext) => string | null;
  /** 需要哪种上下文才可访问；undefined = 无需上下文 */
  requires?: WorkspaceKind;
  /**
   * 功能未开放时的 tooltip 文案。**只改提示不禁用按钮**：
   * 点进去由路由渲染锁屏页说明"缺什么、怎么开"，比一个点不动的图标更能交代状态。
   */
  lockedHint?: string;
  /** 交给 EntriesView 渲染的 navigationRegistry id */
  itemIds?: string[];
}

export const ACTIVITY_ITEMS: ActivityItem[] = [
  {
    id: 'novels',
    title: '作品',
    icon: 'book',
    filledIcon: 'filled-book',
    zone: 'top',
    sideView: 'novels',
    // 书架主页 / 作品详情 / 章节编辑器（含创作工具页）：左侧作品树与章节树是真正的导航
    workspacePanel: 'show',
    pathPrefixes: ['/', '/books', '/chapters'],
    defaultPath: '/',
  },
  {
    id: 'incubation',
    title: '孵化项目',
    icon: 'compass',
    filledIcon: 'filled-compass',
    zone: 'top',
    sideView: 'projects',
    /* show 而不是 hide（T-207 的一处判断，理由两条，都实测过）：
       ① 这一组的面板正文是**孵化项目树**（ProjectListView：阶段、字数、新建/删除），
          与「作品」组的作品树同性质——任务里 show 的理由正是「左侧的作品树真有用」；
       ② 书架主页头部的「作品 ↔ 孵化」分段切换会导航到 /incubate（SideBar 的 swappable 分支），
          把它设成 hide 之后点「孵化」会跳到 /incubate 然后侧栏整条消失，用户看到的是「点了没反应」。
       代价是 /incubate/:id/workspace 那一页壳侧栏与页面自带来源栏并存（双层左栏）——
       这一条列进交付报告的「待确认」，改回 hide 只需把下面这个词换掉。 */
    workspacePanel: 'show',
    /* 待拍板全改 C-2（2026-12-18）：左栏点「孵化项目」进项目列表页
       （书架「作品孵化」页签），导航不带写副作用——不再直达 /incubate
       承载页重定向最近项目、更不直接新建；新建走列表页主按钮。
       /incubate 路由保留给 deep-link/扫榜回跳兜底。 */
    pathPrefixes: ['/incubate'],
    defaultPath: '/?tab=incubation',
  },
  {
    id: 'cover',
    title: '封面创作',
    // 用户明确要求顺序：作品、孵化、封面、扫榜、漫剧、素材、设置
    icon: 'palette',
    filledIcon: 'filled-palette',
    zone: 'top',
    sideView: 'entries',
    /* T-378：从 hide 翻回默认 show。原先的理由是「单页工作台，侧栏只有一条入口」，
       但代价是点进封面页左侧整条消失（审计 S-01 的报障原文）。
       现在左栏换成这一组的 nav（entries：封面创作 / AI 扫榜 / 漫剧工坊这些同族入口都在
       navigationRegistry 里），列本身不消失——这才是本体的行为。 */
    pathPrefixes: ['/cover'],
    defaultPath: '/cover',
    itemIds: ['cover'],
  },
  {
    id: 'market',
    title: 'AI 扫榜/排行榜',
    icon: 'trophy',
    filledIcon: 'filled-trophy',
    zone: 'top',
    sideView: 'entries',
    /* T-378：用户报障的那一页（「点了没反应，侧栏不见了」）现在默认就出左栏。 */
    pathPrefixes: ['/market', '/ranking', '/read'],
    defaultPath: '/market',
    itemIds: ['market'],
  },
  {
    id: 'drama',
    title: '漫剧工坊',
    icon: 'clapperboard',
    filledIcon: 'filled-clapperboard',
    zone: 'top',
    sideView: 'entries',
    /* T-378：同样从 hide 翻回默认 show——漫剧工坊是功能页，不是沉浸画布。 */
    pathPrefixes: ['/creative/drama'],
    defaultPath: '/creative/drama',
    lockedHint: '漫剧工坊',
    itemIds: ['drama-workshop'],
  },
  {
    id: 'materials',
    title: '素材与灵感',
    icon: 'lightbulb',
    filledIcon: 'filled-lightbulb',
    zone: 'top',
    sideView: 'entries',
    /* T-368（用户拍板）：素材族的左栏从 hide 翻成 show——它不再是「四条互跳的空列」，
       而是「功能」（这一组的页面清单，registry 派生）+（仅在灵感暂存箱）「来源」两节。
       panelPaths 必须把**功能清单里每一个页面**都罩住：漏一个，点进去左栏就地消失，
       用户只能按后退键（用户就是这么报的）。清单与面板覆盖是同一份前缀，别再分开维护。 */
    workspacePanel: 'show',
    panelKind: 'materials-nav',
    panelTitle: '素材',
    panelPaths: ['/inspirations', '/meme3', '/meme2', '/trope-library', '/melt', '/learning', '/fusion'],
    pathPrefixes: ['/inspirations', '/fusion', '/meme3', '/meme2', '/trope-library', '/learning', '/melt'],
    defaultPath: '/inspirations',
    // 素材与灵感、梗库、学习引擎、熔书库统一导航入口
    // fusion 自 2026-09-30 起不再单列侧栏项（见 navigationRegistry 注释），故不放进 itemIds；
    // /fusion 路由仍在 pathPrefixes 里，用于活动栏高亮。
    itemIds: ['inspiration', 'meme3', 'melt', 'learning'],
  },
  {
    id: 'system',
    title: '模型与设置',
    icon: 'settings',
    filledIcon: 'filled-settings',
    zone: 'bottom',
    sideView: 'entries',
    /* T-368（用户拍板）：设置页左栏 = 「页面」+「系统设置分区」两节，点分区走既有的 ?tab=，
       主区顶部那排横向 tab 撤掉，避免两套导航并存。
       panelPaths 罩住「页面」里每一个地址：模型配置/技能管理/插件/本地推理引擎/手机访问/
       历史对话进得去也回得来（进去后左栏还在，当前项高亮）。 */
    workspacePanel: 'show',
    panelKind: 'settings-nav',
    panelTitle: '设置',
    panelPaths: ['/settings', '/ai/models', '/ai/skills', '/plugins', '/history', '/mobile', '/m/memo', '/mcp'],
    // 涵盖模型配置、技能管理、手机访问、插件、历史对话与系统设置
    // /history（T-206）：路由与 navigationRegistry 都早就有它，唯独这里漏了前缀，
    // 于是打开历史对话页时壳判定「这个地址不属于任何视图」、活动栏整条不点亮。
    pathPrefixes: ['/ai/models', '/ai/skills', '/ai', '/plugins', '/settings', '/mcp', '/mobile-sync', '/mobile', '/m/memo', '/history'],
    defaultPath: '/settings',
    /* 顺序 = 用户口述的顺序（模型配置/技能管理/插件/本地推理引擎/手机访问/历史对话/系统设置），
       并且「系统设置」必须排最后：它是分区树的父节点，父节点排在中段时，
       树会把「页面」这一节劈成上下两半（实测截图里 本地推理引擎 落在树下面，看着像另一节）。 */
    itemIds: ['models', 'skills', 'plugins', 'local-engine', 'mobile-sync', 'history', 'settings'],
  },
];

/**
 * 活动项匹配：最长前缀；**无命中返回 null**。
 * 工具页 /chapters/:readerId/tools/:tool 归属「作品」组——工具是作品的从属页面，
 * 原独立的 'tools' 活动项已撤（入口搬到面包屑行 ToolNavLinks）。
 * 不再收 search 参数：唯一靠 query 表达的「质检」已移除，
 * 视图归属只由 pathname 决定，query 不参与（否则同一页面换个 query 就换侧栏）。
 *
 * 这里原本兜底回落 'novels'，测过之后改成 null：/404、/500 和任意拼错的地址
 * （旧书签 /pipeline、/cover 现在都落进兜底 404）会被宣贯成「作品组的页面」——
 * 活动栏点亮在作品、侧栏换成作品列表、面包屑写「作品 ›」，三处一起说谎。
 * 无主 = 三处都不表态，而不是替用户挑一个归属。
 */
export function matchActivityId(pathname: string): string | null {
  let best: string | null = null;
  let bestLen = -1;
  for (const item of ACTIVITY_ITEMS) {
    for (const prefix of item.pathPrefixes) {
      if (prefix === '/') {
        // 根地址算「长度为 0 的命中」：能赢过初值 null，但仍会被任何更长的前缀盖掉
        if (pathname === '/' && bestLen < 0) {
          bestLen = 0;
          best = item.id;
        }
        continue;
      }
      if (!pathname.startsWith(prefix)) continue;
      if (prefix.length > bestLen) {
        bestLen = prefix.length;
        best = item.id;
      }
    }
  }
  return best;
}

export function findActivityItem(id: string | null): ActivityItem | undefined {
  if (!id) return undefined;
  return ACTIVITY_ITEMS.find((i) => i.id === id);
}

/** 地址 → 活动项（归属的唯一出口，消费方别再各自配对调用 findActivityItem(matchActivityId(...))） */
export function activityItemForPath(pathname: string): ActivityItem | undefined {
  return findActivityItem(matchActivityId(pathname));
}

/**
 * 左侧工作区面板显不显示（唯一判定出口，SideBar 与 MainLayout 都只认它）。
 *
 * **默认 show**（T-378）：只有显式写 `workspacePanel: 'hide'` 的活动项才不出列；
 * `sideView: 'none'`（W0）是另一句显式声明，同样不出列。
 * 现状：7 个活动项一个都没写 hide——左侧栏对所有功能页常驻。
 */
export function showsWorkspacePanel(item: ActivityItem | undefined): boolean {
  if (!item) return false;
  return item.workspacePanel !== 'hide' && item.sideView !== 'none';
}

/**
 * 按地址判定（壳的两个消费方共用的唯一口径）。
 *
 * 2026-12-18 用户定版：左侧栏只在主页（/ 书架，含 /?tab=incubation 孵化页签）
 * 显示；其他所有页面（孵化工作区、扫榜/市场、封面、漫剧、素材、设置、编辑器、
 * 内置浏览器、无主地址）一律不出列，内容区全宽，回主页靠顶栏主页标签。
 * 章节树/设置分区/灵感来源筛选早已迁入各页内左列，不依赖本列；
 * 折叠状态存 layout store 不动，回主页恢复上次形态。
 * 活动项的 workspacePanel/panelPaths 声明保留作归属数据，不再决定显隐。
 */
export function showsWorkspacePanelForPath(pathname: string): boolean {
  return pathname === '/';
}

/**
 * 这条路地址上到底出不出面板（T-368 补上 panelPaths 这半句）。
 *
 * showsWorkspacePanel(item) 只回答「这一组值不值 260px」，回答不了「这一组的每一页都值吗」。
 * panelPaths 就是给这种「组内只有某几页有正文」的情况用的，比较用**前缀**
 * （与 pathPrefixes 同规则：'/settings' 罩住 /settings/local-engine 这类子页）。
 */
export function showsWorkspacePanelAt(item: ActivityItem | undefined, pathname: string): boolean {
  if (!showsWorkspacePanel(item)) return false;
  if (!item || !item.panelPaths) return true;
  return item.panelPaths.some((prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`));
}

/** 这条路地址上左栏正文画什么（不写 panelKind 的返回 undefined，交给 sideView 老分派） */
export function panelKindForPath(pathname: string): PanelKind | undefined {
  const item = activityItemForPath(pathname);
  if (!item || !showsWorkspacePanelAt(item, pathname)) return undefined;
  return item.panelKind;
}

/** 左栏头部标题：导航面板有自己的名字（「设置」而不是活动项的「模型与设置」） */
export function panelTitleForPath(pathname: string): string {
  const item = activityItemForPath(pathname);
  return item?.panelTitle ?? sideBarTitle(item);
}

/**
 * 功能页标签（2026-09-30）：素材与灵感 / AI 扫榜/排行榜 / 梗库 / 学习引擎 / AI 能力 / 模型与设置
 * 这六组是「页面」而不是「对象」——点活动栏打开时也要有自己的标签
 * （VS Code 设置页同语义），否则主区被换掉却没有任何标签能点回去。
 *
 * 返回该路径所属功能页的标签身份；书架 / 对象页 / 未知路径返回 null
 * （对象页由 EditorTabRow 的对象逻辑开标签，'novels' 兜底不参与）。
 * 最长前缀胜出：/ai/models 必须归 system 而不是 ai（与 matchActivityId 同规则）。
 */
/** 封面创作（/cover）：与「AI 扫榜/排行榜」同为用户明确要求保留的功能页标签 */
const PAGE_TAB_ITEM_IDS = ['cover', 'market', 'drama', 'materials', 'system'];
/** 旧口径同组共享标签的 key（page:market 等）：恢复时清掉，避免与按页标签并存重复 */
export const LEGACY_SHARED_PAGE_TAB_KEYS = PAGE_TAB_ITEM_IDS.map((id) => `page:${id}`);

export interface PageTabIdentity {
  key: string;
  id: string;
  title: string;
}

export function pageTabForPath(pathname: string): PageTabIdentity | null {
  // 独立工作区标签页有自己的 tab（page:<path>），不得归并到所属活动组的共享标签（否则会覆盖主标签路径导致无法来回切换）
  if (
    pathname.startsWith('/read/') ||
    pathname === '/ranking/insight' ||
    pathname.startsWith('/ranking/insight/') ||
    pathname === '/ranking/cross-platform' ||
    pathname.startsWith('/ranking/cross-platform/') ||
    pathname === '/bookshelf/rag' ||
    pathname.startsWith('/bookshelf/downloaded/') ||
    pathname === '/fusion'
  ) {
    return null;
  }
  let best: ActivityItem | null = null;
  let bestLen = -1;
  for (const item of ACTIVITY_ITEMS) {
    if (!PAGE_TAB_ITEM_IDS.includes(item.id)) continue;
    for (const prefix of item.pathPrefixes) {
      if (prefix === '/' || !pathname.startsWith(prefix)) continue;
      if (prefix.length > bestLen) {
        bestLen = prefix.length;
        best = item;
      }
    }
  }
  /* 待拍板全改 C-4（2026-12-18）标签统一规则：对象页（作品/孵化项目/
     浏览器/独立工作区）按对象开标签；工作台型功能页（封面/扫榜/漫剧/
     素材/系统）按**页**开标签——旧口径同组共享一个标签，梗库打开后点
     熔书库会把标签原地改名换址，两个工作台没法并存。主页与孵化列表
     不开标签（主页固定标签 + 左栏高亮已指示位置）。 */
  return best ? { key: `page:${pathname}`, id: best.id, title: best.title } : null;
}

/**
 * 侧栏头部标题：活动项标题；无主地址给「工作区」。
 * 只给侧栏头部用——头部必须有一段非空文字，否则那条 32px 的头是空的。
 * 面包屑不能用它的兜底值，否则「工作区」会被当成一个视图名画进视图段。
 */
export function sideBarTitle(item: ActivityItem | undefined): string {
  return item?.title ?? '工作区';
}

/**
 * 标签图标。功能页**直接取活动栏那一份注册表**——图标不许存在第二张表，
 * 否则活动栏改了名/换了图标，标签行会悄悄变成另一套语义。
 *
 * 它存在的理由是窄标签：Chrome 挤到极限时不显示文字只显示 favicon，
 * 靠图标认类别。没有图标，标签就只能挤成「梗…」这种没法认的样子。
 */
export function tabIconFor(kind: string, id: string): IconName {
  if (kind === 'page') {
    const item = ACTIVITY_ITEMS.find((a) => a.id === id);
    if (item) return item.icon;
  }
  // 内置浏览器标签： globe 图标（Chrome 用 favicon，这里没有 favicon 就用地球）
  if (kind === 'browser') return 'globe';
  if (kind === 'project' || kind === 'session') return 'compass';
  return 'book-marked';
}
