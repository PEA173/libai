/* ============================================================
 * 路由路径清单 + 旧地址映射 + 标签页路径校验
 *
 * 纯数据/纯函数，**不 import 任何组件**：它既要被路由表（router/index.tsx）使用，
 * 也要被标签恢复（EditorTabRow）使用，还要被路由一致性测试当对照物。
 *
 * 为什么要有它：工作区标签把「上次打开的路径」存进 localStorage，代码里改了路由
 * （例：模型配置从 /ai-tools/model-config 变成 /ai/models），旧标签刷新后仍旧指向
 * 已经不存在的老地址，主区就落进 404。所以恢复标签时必须校验：能映射就映射到新地址，
 * 映射不到就把这条标签丢掉 —— 不是把用户带到一张 404 页上。
 *
 * 同步纪律：本清单与 router/index.tsx 的 routeConfig 必须一致，
 * router/__tests__/routeConsistency.test.ts 逐条比对，改了一边没改另一边即红。
 * ============================================================ */

/** 应用登记的全部路由路径（含嵌套子路由，统一写成绝对路径）。不含兜底 '*'。 */
export const ROUTE_PATHS: readonly string[] = [
  /* 书架与作品管理 */
  '/',
  '/books/:id/detail',
  '/books/:id/settings',
  /* 小说孵化 */
  '/incubate',
  '/incubate/:projectId/workspace',
  /* 创作中心 */
  '/chapters/:id',
  '/chapters/:novelId/tools',
  '/chapters/:novelId/tools/:tool',
  /* AI 工具箱 */
  '/ai/models',
  '/ai/skills',
  '/learning',
  '/ai/learning',
  /* 内置浏览器 / 独立阅读 / 封面 / 市场 */
  '/browser/:tabId',
  '/read/:bookId',
  '/cover',
  '/market',
  /* 漫剧工坊 */
  '/creative/drama',
  '/creative/drama/:projectId',
  /* 梗库（含 V3 五个一级区域与详情） */
  '/trope-library',
  '/meme2',
  '/meme2/:id',
  '/meme2/work-fit',
  '/meme2/incubation',
  '/meme3',
  '/meme3/workshop',
  '/meme3/space',
  '/meme3/apply',
  '/meme3/incubation',
  '/meme3/meme/:id',
  /* 素材 / 灵感 / 熔书 / 融合 */
  '/inspirations',
  '/melt',
  '/fusion',
  '/fusion/:sessionId',
  /* 排行榜 */
  '/ranking',
  '/ranking/insight',
  '/ranking/cross-platform',
  '/bookshelf/rag',
  '/bookshelf/downloaded/:bookId',
  /* 系统设置与手机访问 */
  '/settings',
  '/settings/mobile',
  '/mobile-sync',
  '/mobile',
  '/mobile/memo',
  '/m/memo',
  '/settings/local-engine',
  '/settings/health',
  '/settings/obsidian',
  '/settings/mcp',
  '/mcp',
  '/plugins',
  /* 微插件运行页：此前漏登记，routeConsistency h 条一直红，标签恢复也会误丢它 */
  '/plugins/run/:slug',
  '/settings/plugins',
  '/history',
  /* 错误页（/404 自身是兜底页，不属于"必须渲染出正常内容"的口径） */
  '/404',
  '/500',
];

/**
 * 历史地址 → 现地址。只收「确实用过、后来搬家」的路径，不猜。
 * 路由表按本表自动补 `<Navigate replace>`，标签恢复也按它改写旧路径，
 * 两处共用一张表，避免"代码里改了路径、别处还引用旧路径"。
 */
export const LEGACY_PATH_REDIRECTS: Readonly<Record<string, string>> = {
  /* 模型配置：从 AI 工具箱的旧命名空间搬到 /ai/models */
  '/ai-tools/model-config': '/ai/models',
  '/ai-tools/models': '/ai/models',
  '/ai-tools': '/ai/models',
  '/ai/model-config': '/ai/models',
  '/model-config': '/ai/models',
  '/settings/model-config': '/ai/models',
  /* 技能管理 / 学习引擎的旧命名空间 */
  '/ai-tools/skills': '/ai/skills',
  '/ai-tools/learning': '/learning',
  /* 「Agent 状态与设置」整页已按用户裁定删除（T-053 / git 2720657，-1866 行）：
     DSH 不需要那页。它的能力现在在 设置 › 智能体安全与权限（?tab=agent_security），
     所以这三条旧地址一律改投那一格，而不是让它落进兜底 404 —— 旧书签和外部按钮
     指向的是「设置智能体权限」这件事，不是一条不存在的页面。
     同时这也是 /agent 的**归属结论**（T-412）：它不该在活动栏里占一项，
     因为它没有自己的界面；改投之后用户落在一个有主的位置（侧栏点亮「模型与设置」、
     面包屑写「系统设置」），既知道自己在哪，也有返回路径。
     钉法见 e2e/shell-sweep.spec.ts 的「旧地址重定向仍生效」表。 */
  '/agent': '/settings?tab=agent_security',
  '/settings/agent': '/settings?tab=agent_security',
  '/settings/ai-assistant': '/settings?tab=agent_security',
  /* 历史能力注册表 / Agent 远控旧路由重定向 */
  '/bookshelf': '/',
  '/deconstruct': '/',
  '/outline': '/',
  '/narrative/foreshadow': '/',
  '/narrative/causality': '/',
  '/v13-features': '/',
  '/chat': '/history',
  '/group-chat': '/history',
};

/** 把 '路径?查询#锚点' 拆成三段，供只校验路径部分使用 */
export function splitRoutePath(raw: string): { pathname: string; search: string; hash: string } {
  const source = (raw || '').trim();
  const hashAt = source.indexOf('#');
  const hash = hashAt >= 0 ? source.slice(hashAt) : '';
  const noHash = hashAt >= 0 ? source.slice(0, hashAt) : source;
  const searchAt = noHash.indexOf('?');
  const search = searchAt >= 0 ? noHash.slice(searchAt) : '';
  const pathname = (searchAt >= 0 ? noHash.slice(0, searchAt) : noHash) || '/';
  return { pathname, search, hash };
}

/** 路由模式 → 正则：`:param` 吃一段、`*` 吃其余 */
function toPattern(pathname: string): RegExp {
  const segs = pathname.split('/').map((seg) => {
    if (seg === '*') return '.*';
    if (seg.startsWith(':')) return '[^/]+';
    return seg.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  });
  return new RegExp('^' + segs.join('/') + '/?$');
}

const ROUTE_PATTERNS: readonly RegExp[] = ROUTE_PATHS.map(toPattern);

/** 这个路径是否仍然由路由表承载（查询串与锚点不参与判定） */
export function isRegisteredRoutePath(pathname: string): boolean {
  const { pathname: path } = splitRoutePath(pathname);
  const normalized = path.length > 1 ? path.replace(/\/$/, '') : path;
  return ROUTE_PATTERNS.some((re) => re.test(normalized));
}

/**
 * 旧地址还原：命中映射表就换到新地址（查询串/锚点原样保留），
 * 未命中但本身仍是登记路径就原样返回，两者都不是则返回 null（= 该标签已失效，应丢弃）。
 */
export function resolveRoutePath(raw: string): string | null {
  const { pathname, search, hash } = splitRoutePath(raw);
  const normalized = pathname.length > 1 ? pathname.replace(/\/$/, '') : pathname;

  if (isRegisteredRoutePath(normalized)) return `${normalized}${search}${hash}`;

  // 最长前缀匹配：'/' 开头的键优先，避免 '/ai-tools/models' 被 '/ai-tools' 抢先
  const candidates = Object.keys(LEGACY_PATH_REDIRECTS)
    .filter((from) => normalized === from || normalized.startsWith(`${from}/`))
    .sort((a, b) => b.length - a.length);
  for (const from of candidates) {
    const base = LEGACY_PATH_REDIRECTS[from];
    const tail = normalized.slice(from.length);
    const mapped = `${base}${tail}`;
    if (isRegisteredRoutePath(mapped)) return `${mapped}${search}${hash}`;
    if (isRegisteredRoutePath(base)) return `${base}${search}${hash}`;
  }
  return null;
}

/** 标签页路径对账的结果：keep = 可保留（path 已改写成现地址），drop = 已失效应丢弃 */
export interface TabPathReconcile<T extends { key: string; path: string }> {
  keep: T[];
  /** 被丢掉标签的 key（调用方负责关掉它们并写一条诊断日志） */
  drop: string[];
}

/**
 * 标签恢复时的路径校验（纯函数，易于断言）：旧路径能映射就改写，映射不到就丢弃。
 * 不校验就会把用户带回一张 404 页 —— 这正是「模型与设置」标签页显示不存在的起因。
 */
export function reconcileTabPaths<T extends { key: string; path: string }>(
  tabs: readonly T[],
): TabPathReconcile<T> {
  const keep: T[] = [];
  const drop: string[] = [];
  for (const tab of tabs) {
    const resolved = resolveRoutePath(tab.path);
    if (!resolved) {
      drop.push(tab.key);
      continue;
    }
    keep.push(resolved === tab.path ? tab : { ...tab, path: resolved });
  }
  return { keep, drop };
}

/**
 * 路由表补充项：旧地址一律 301 式重定向到现地址（刷新落在旧地址也不再看到 404）。
 * 由 router/index.tsx 展开进 routeConfig，本文件不 import React。
 */
export const LEGACY_ROUTE_REDIRECTS: ReadonlyArray<{ path: string; to: string }> =
  Object.entries(LEGACY_PATH_REDIRECTS).map(([path, to]) => ({ path, to }));
