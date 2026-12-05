/**
 * 路由代码分块预加载器（Hover 预取 + 空闲预热）
 *
 * 与 router/index.tsx 共用同一批 dynamic import 工厂函数：
 * 1. 鼠标悬停或键盘聚焦侧栏项、设置项、顶部标签时即刻预取对应页面 JS chunk，
 *    点击落地前（通常 100~250ms）模块已下载解析完成，消除首次切页白屏/转圈。
 * 2. 应用首屏渲染稳定后利用浏览器空闲时间（requestIdleCallback）错峰预热高频主页面。
 */

export type RouteModuleLoader = () => Promise<unknown>;

export const routeLoaders = {
  bookshelf: () => import('../views/bookshelf/Bookshelf'),
  bookSettings: () => import('../views/bookshelf/BookSettings'),
  novelDetail: () => import('../views/bookshelf/NovelDetail'),
  chapterEditor: () => import('../views/editor/ChapterEditor'),
  toolsLayout: () => import('../reader/ToolsLayout'),
  modelConfig: () => import('../views/ai-tools/ModelConfig'),
  plugins: () => import('../views/plugins/Plugins'),
  microPluginRunner: () => import('../views/plugins/MicroPluginRunner'),
  historyConsole: () => import('../views/history/HistoryConsole'),
  skillManagerPro: () => import('../views/ai-tools/SkillManagerPro'),
  learningEngine: () => import('../views/ai-tools/LearningEngine'),
  browserTab: () => import('../components/browser/BrowserTab'),
  bookReadTab: () => import('../views/reader/BookReadTab'),
  coverStudio: () => import('../views/cover/CoverStudio'),
  marketRadar: () => import('../views/market/MarketRadar'),
  dramaWorkshop: () => import('../views/drama/DramaWorkshop'),
  dramaProjectDetail: () => import('../views/drama/DramaProjectDetail'),
  memeAppShell: () => import('../views/meme-library-v3/MemeAppShell'),
  radarZone: () => import('../views/meme-library-v3/zones/RadarZone'),
  workshopZone: () => import('../views/meme-library-v3/zones/WorkshopZone'),
  spaceZone: () => import('../views/meme-library-v3/zones/SpaceZone'),
  applyZone: () => import('../views/meme-library-v3/zones/ApplyZone'),
  incubationZone: () => import('../views/meme-library-v3/zones/IncubationZone'),
  memeDetailV3: () => import('../views/meme-library-v3/MemeDetailV3'),
  inspirationBox: () => import('../views/inspiration/InspirationBox'),
  meltLibrary: () => import('../views/melt/MeltLibrary'),
  fusionWorkspace: () => import('../views/fusion/FusionWorkspace'),
  ranking: () => import('../views/ranking/Ranking'),
  settings: () => import('../views/settings/Settings'),
  mobileCompanionView: () => import('../views/mobile/MobileCompanionView'),
  mobileMemoView: () => import('../views/mobile/MobileMemoView'),
  localEngine: () => import('../views/settings/LocalEngine'),
  incubateEntry: () => import('../views/incubation/IncubateEntry'),
  incubationWorkspace: () => import('../views/incubation/IncubationWorkspace'),
  notFound: () => import('../views/NotFound'),
  serverError: () => import('../views/ServerError'),
} as const;

type LoaderKey = keyof typeof routeLoaders;

const prefetchedKeys = new Set<LoaderKey>();

function triggerLoader(key: LoaderKey): void {
  if (prefetchedKeys.has(key)) return;
  prefetchedKeys.add(key);
  void routeLoaders[key]().catch((err) => {
    // 预加载失败仅清理标记以便下次重试，不阻塞页面交互
    prefetchedKeys.delete(key);
    console.warn(`[routePrefetch] 预加载 ${key} 失败:`, err);
  });
}

/** 按路径解析对应页面 chunk 并触发静默预加载 */
export function prefetchRoute(path?: string | null): void {
  if (!path) return;
  const cleanPath = path.split('?')[0].split('#')[0] || '/';
  if (cleanPath === '/' || cleanPath === '/bookshelf') {
    triggerLoader('bookshelf');
    return;
  }
  if (cleanPath === '/cover') {
    triggerLoader('coverStudio');
    return;
  }
  if (cleanPath === '/market') {
    triggerLoader('marketRadar');
    return;
  }
  if (cleanPath === '/ranking') {
    triggerLoader('ranking');
    return;
  }
  if (cleanPath === '/settings/local-engine') {
    triggerLoader('localEngine');
    return;
  }
  if (cleanPath.startsWith('/settings')) {
    triggerLoader('settings');
    return;
  }
  if (cleanPath === '/ai/models') {
    triggerLoader('modelConfig');
    return;
  }
  if (cleanPath === '/ai/skills') {
    triggerLoader('skillManagerPro');
    return;
  }
  if (cleanPath === '/plugins') {
    triggerLoader('plugins');
    return;
  }
  if (cleanPath === '/history') {
    triggerLoader('historyConsole');
    return;
  }
  if (cleanPath === '/inspirations') {
    triggerLoader('inspirationBox');
    return;
  }
  if (cleanPath === '/melt') {
    triggerLoader('meltLibrary');
    return;
  }
  if (cleanPath === '/learning' || cleanPath === '/ai/learning') {
    triggerLoader('learningEngine');
    return;
  }
  if (cleanPath.startsWith('/fusion')) {
    triggerLoader('fusionWorkspace');
    return;
  }
  if (cleanPath === '/creative/drama') {
    triggerLoader('dramaWorkshop');
    return;
  }
  if (cleanPath.startsWith('/creative/drama/')) {
    triggerLoader('dramaProjectDetail');
    return;
  }
  if (cleanPath === '/incubate') {
    triggerLoader('incubateEntry');
    triggerLoader('incubationWorkspace');
    return;
  }
  if (cleanPath.startsWith('/incubate/')) {
    triggerLoader('incubationWorkspace');
    return;
  }
  if (cleanPath.startsWith('/chapters/') && cleanPath.includes('/tools')) {
    triggerLoader('toolsLayout');
    return;
  }
  if (cleanPath.startsWith('/chapters/')) {
    triggerLoader('chapterEditor');
    return;
  }
  if (cleanPath.startsWith('/books/') && cleanPath.endsWith('/settings')) {
    triggerLoader('bookSettings');
    return;
  }
  if (cleanPath.startsWith('/books/')) {
    triggerLoader('novelDetail');
    return;
  }
  if (cleanPath.startsWith('/meme3')) {
    triggerLoader('memeAppShell');
    triggerLoader('radarZone');
    return;
  }
  if (cleanPath.startsWith('/browser/')) {
    triggerLoader('browserTab');
    return;
  }
  if (cleanPath.startsWith('/read/')) {
    triggerLoader('bookReadTab');
  }
}

let warmupScheduled = false;

/** 首屏渲染完成后在空闲时段错峰预热最高频的几个主页面 chunk */
export function scheduleCoreRoutesWarmup(): () => void {
  if (warmupScheduled || typeof window === 'undefined') return () => {};
  if (window.location.pathname.startsWith('/mobile')) return () => {};
  warmupScheduled = true;

  const queue: LoaderKey[] = [
    'bookshelf',
    'coverStudio',
    'marketRadar',
    'settings',
    'modelConfig',
    'localEngine',
    'incubationWorkspace',
    'inspirationBox',
    'dramaWorkshop',
    'plugins',
    'skillManagerPro',
  ];

  const timers: number[] = [];
  let idleId: number | null = null;
  let cancelled = false;

  const runStep = (idx: number) => {
    if (cancelled || idx >= queue.length) return;
    triggerLoader(queue[idx]);
    const t = window.setTimeout(() => runStep(idx + 1), 220);
    timers.push(t);
  };

  const startTimer = window.setTimeout(() => {
    if (cancelled) return;
    const ric = (window as unknown as { requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number }).requestIdleCallback;
    if (typeof ric === 'function') {
      idleId = ric(() => runStep(0), { timeout: 2000 });
    } else {
      runStep(0);
    }
  }, 1400);
  timers.push(startTimer);

  return () => {
    cancelled = true;
    for (const t of timers) window.clearTimeout(t);
    const cic = (window as unknown as { cancelIdleCallback?: (id: number) => void }).cancelIdleCallback;
    if (idleId !== null && typeof cic === 'function') cic(idleId);
  };
}
