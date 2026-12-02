/**
 * browserEvents.ts — 内置浏览器的「标签页 ↔ 侧栏」通信约定
 *
 * 书签和常用网站住在侧栏（内置浏览器自己的面板），但真正导航的是主区的标签页。
 * 两者之间没有共同祖先 store（标签页身份在 useEditorTabsStore，导航状态在
 * BrowserEngine 的局部 state），所以用一个极窄的 window 事件桥：
 *   - 侧栏点击 → BROWSER_NAVIGATE_EVENT（带 sessionId，只有对应标签页响应）
 *   - 标签页收藏 → BROWSER_BOOKMARKS_CHANGED_EVENT（侧栏刷新书签列表）
 * 事件名与 localStorage 键集中在这里声明，避免两边各写一份字符串而悄悄错位。
 */

/** 侧栏 → 标签页：请在指定会话里打开这个网址 */
export const BROWSER_NAVIGATE_EVENT = 'browser-navigate';
/** 标签页 → 侧栏：书签变了，重新读一次 */
export const BROWSER_BOOKMARKS_CHANGED_EVENT = 'browser-bookmarks-changed';
/**
 * 设置页 / 启动上报 → 所有浏览器标签页：内核已按新渲染密度重启。
 *
 * 换密度必须重启内核，重启会清空后端所有会话（page 全关了）。标签页收到这个事件
 * 就重跑连接 effect（重新 POST /sessions + 连流），否则画面会永久定格在旧会话上。
 */
export const BROWSER_ENGINE_RESTARTED_EVENT = 'browser-engine-restarted';
/** 收藏网址的本地存储键 */
export const LS_BOOKMARKS = 'web-browser-bookmarks';
/** 常用网站（用户编辑后的列表）的本地存储键 */
export const LS_SHORTCUTS = 'web-browser-shortcuts';
/** 侧栏编辑了常用网站 → 新标签页与侧栏都重读一次 */
export const BROWSER_SHORTCUTS_CHANGED_EVENT = 'browser-shortcuts-changed';

export interface BrowserNavigateDetail {
  sessionId: string;
  url: string;
}

export interface BrowserBookmarkItem {
  url: string;
  title: string;
  createdAt?: number;
}

export const LS_HISTORY = 'web-browser-history';
export const BROWSER_HISTORY_CHANGED_EVENT = 'browser-history-changed';

export interface BrowserHistoryItem {
  id: string;
  url: string;
  title: string;
  visitedAt: number;
}

/** 当前活动浏览器会话的网页信息记录（供全局 AI 助手与系统感知使用） */
export interface ActiveBrowserPageInfo {
  sessionId: string;
  url: string;
  title: string;
  updatedAt: number;
}

let _activeBrowserPage: ActiveBrowserPageInfo | null = null;

export function updateActiveBrowserPage(info: { sessionId: string; url: string; title: string }): void {
  _activeBrowserPage = {
    ...info,
    updatedAt: Date.now(),
  };
}

export function getActiveBrowserPage(): ActiveBrowserPageInfo | null {
  return _activeBrowserPage;
}

/** 读书签（向后兼容字符串与对象，脏数据丢弃） */
export function readBookmarks(): BrowserBookmarkItem[] {
  try {
    const raw = localStorage.getItem(LS_BOOKMARKS);
    const arr = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(arr)) return [];
    return arr
      .map((item) => {
        if (typeof item === 'string') {
          return { url: item, title: '' };
        }
        if (item && typeof item === 'object' && typeof item.url === 'string') {
          return {
            url: item.url,
            title: typeof item.title === 'string' ? item.title : '',
            createdAt: typeof item.createdAt === 'number' ? item.createdAt : undefined,
          };
        }
        return null;
      })
      .filter((x): x is BrowserBookmarkItem => Boolean(x && x.url));
  } catch (e) {
    console.error('[WebBrowser] 读取书签失败:', e);
    return [];
  }
}

export function dispatchBrowserNavigate(sessionId: string, url: string): void {
  window.dispatchEvent(
    new CustomEvent<BrowserNavigateDetail>(BROWSER_NAVIGATE_EVENT, {
      detail: { sessionId, url },
    }),
  );
}

export function dispatchBookmarksChanged(): void {
  window.dispatchEvent(new CustomEvent(BROWSER_BOOKMARKS_CHANGED_EVENT));
}

/** 广播「内核已按新渲染密度重启」，让所有浏览器标签页重建会话 */
export function dispatchEngineRestarted(): void {
  window.dispatchEvent(new CustomEvent(BROWSER_ENGINE_RESTARTED_EVENT));
}

/** 写书签；返回是否成功 */
export function writeBookmarks(list: BrowserBookmarkItem[]): boolean {
  try {
    localStorage.setItem(LS_BOOKMARKS, JSON.stringify(list));
    dispatchBookmarksChanged();
    return true;
  } catch (e) {
    console.error('[WebBrowser] 写入书签失败:', e);
    return false;
  }
}

/** 读历史记录 */
export function readHistory(): BrowserHistoryItem[] {
  try {
    const raw = localStorage.getItem(LS_HISTORY);
    const arr = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(arr)) return [];
    return arr.filter(
      (x): x is BrowserHistoryItem =>
        Boolean(x && typeof x.url === 'string' && typeof x.visitedAt === 'number'),
    );
  } catch (e) {
    console.error('[WebBrowser] 读取历史记录失败:', e);
    return [];
  }
}

/** 记录一条历史 */
export function recordHistory(url: string, title?: string): void {
  if (!url || url === 'about:blank' || url.startsWith('about:')) return;
  try {
    const list = readHistory();
    if (
      list.length > 0 &&
      list[0].url === url &&
      Math.abs(Date.now() - list[0].visitedAt) < 15000
    ) {
      if (title && !list[0].title) {
        list[0].title = title;
        localStorage.setItem(LS_HISTORY, JSON.stringify(list));
        window.dispatchEvent(new CustomEvent(BROWSER_HISTORY_CHANGED_EVENT));
      }
      return;
    }
    const item: BrowserHistoryItem = {
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      url,
      title: title || '',
      visitedAt: Date.now(),
    };
    // 同一网址只留最新一条（T-448）：原来超过 1 小时就给同一个网址再记一条，
    // 起始页的「最近浏览」于是出现两个一模一样的胶囊（用户截图里作家专区就是两条）。
    const next = [item, ...list.filter((x) => x.url !== url)].slice(0, 200);
    localStorage.setItem(LS_HISTORY, JSON.stringify(next));
    window.dispatchEvent(new CustomEvent(BROWSER_HISTORY_CHANGED_EVENT));
  } catch (e) {
    console.error('[WebBrowser] 记录历史记录失败:', e);
  }
}

/**
 * 按网址去重，保留最新一条（时间倒序）。
 * 读取时不做去重：历史弹窗按原始记录展示；起始页的「最近浏览」用这个函数，
 * 于是老数据里已经存在的重复条目也会合成一个胶囊。
 */
export function dedupeHistoryByUrl(list: BrowserHistoryItem[]): BrowserHistoryItem[] {
  const seen = new Set<string>();
  const out: BrowserHistoryItem[] = [];
  for (const item of [...list].sort((a, b) => (b.visitedAt || 0) - (a.visitedAt || 0))) {
    if (!item || typeof item.url !== 'string' || seen.has(item.url)) continue;
    seen.add(item.url);
    out.push(item);
  }
  return out;
}

/**
 * 按网址删除（起始页的胶囊是去重后的，它的 id 可能对应多条原始记录）：
 * 删一个胶囊就要把该网址的记录全清掉，否则刷新后剩下的那条会让胶囊「复活」。
 */
export function removeHistoryUrl(url: string): void {
  try {
    const list = readHistory().filter((x) => x.url !== url);
    localStorage.setItem(LS_HISTORY, JSON.stringify(list));
    window.dispatchEvent(new CustomEvent(BROWSER_HISTORY_CHANGED_EVENT));
  } catch (e) {
    console.error('[WebBrowser] 删除历史记录失败:', e);
  }
}

/** 删除单条历史 */
export function removeHistoryItem(id: string): void {
  try {
    const list = readHistory().filter((x) => x.id !== id);
    localStorage.setItem(LS_HISTORY, JSON.stringify(list));
    window.dispatchEvent(new CustomEvent(BROWSER_HISTORY_CHANGED_EVENT));
  } catch (e) {
    console.error('[WebBrowser] 删除历史记录失败:', e);
  }
}

/** 清空全部历史 */
export function clearHistory(): void {
  try {
    localStorage.removeItem(LS_HISTORY);
    window.dispatchEvent(new CustomEvent(BROWSER_HISTORY_CHANGED_EVENT));
  } catch (e) {
    console.error('[WebBrowser] 清空历史记录失败:', e);
  }
}

export function dispatchHistoryChanged(): void {
  window.dispatchEvent(new CustomEvent(BROWSER_HISTORY_CHANGED_EVENT));
}

/** 内置浏览器起始页的常用网站（与新标签页 HTML 里的磁贴同一批，保持认知一致） */
export interface BrowserShortcut {
  name: string;
  url: string;
  color: string;
}

/** 出厂默认的常用网站。用户编辑后这份不再被读取，只在「恢复默认」时用。 */
export const DEFAULT_SHORTCUTS: BrowserShortcut[] = [
  { name: '百度', url: 'https://www.baidu.com', color: 'var(--ds-interactive-bg)' },
  { name: '知乎', url: 'https://www.zhihu.com', color: 'var(--ds-info-500)' },
  { name: '哔哩哔哩', url: 'https://www.bilibili.com', color: 'var(--ds-accent)' },
  { name: '微博', url: 'https://weibo.com', color: 'var(--ds-error-500)' },
  { name: '番茄小说', url: 'https://fanqienovel.com', color: 'var(--ds-warning-500)' },
  { name: '起点中文', url: 'https://www.qidian.com', color: 'var(--ds-status-error-fg)' },
  { name: '豆瓣', url: 'https://www.douban.com', color: 'var(--ds-success-500)' },
  { name: 'GitHub', url: 'https://github.com', color: 'var(--ds-neutral-700)' },
];

/**
 * 用户自建磁贴的配色盘。按 url 哈希挑一个，保证同一个网址每次算出来都是同一个颜色
 * （否则重排/重渲染时颜色会跳，看起来像 bug）。不让用户挑颜色：颜色是装饰，
 * 让他多填一项只会让「加一个网站」这件事变重。
 */
const SHORTCUT_PALETTE = [
  'var(--ds-text-secondary)', 'var(--ds-info-500)', 'var(--ds-success-500)', 'var(--ds-error-500)', 'var(--ds-accent)',
  'var(--ds-warning-500)', 'var(--ds-interactive-bg)', 'var(--ds-text-primary)', 'var(--ds-brand-500)', 'var(--ds-status-success-fg)',
];

/** 从 url 算出稳定色；同一 url 永远同一个颜色 */
export function shortcutColorFor(url: string): string {
  let h = 0;
  for (let i = 0; i < url.length; i += 1) h = (h * 31 + url.charCodeAt(i)) >>> 0;
  return SHORTCUT_PALETTE[h % SHORTCUT_PALETTE.length];
}

/** 磁贴上的字：取名称首字（「百度」→百、「GitHub」→G），与出厂默认的写法一致 */
export function shortcutGlyph(name: string): string {
  const t = name.trim();
  return t ? Array.from(t)[0] : '#';
}

/**
 * 把用户输入的地址补成可导航的绝对 URL。
 * 返回 null 表示这个输入连域名都不像（例如只有一堆空格），调用方据此拦下并提示。
 */
export function normalizeShortcutUrl(input: string): string | null {
  const raw = input.trim();
  if (!raw) return null;
  const withScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(raw) ? raw : `https://${raw}`;
  try {
    const u = new URL(withScheme);
    // 必须有域名，且协议得是 http(s)：`https://随便打字` 会被 URL 解析成合法对象但打不开
    if (!u.hostname.includes('.')) return null;
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return null;
    return u.toString();
  } catch {
    return null;
  }
}

function isShortcut(x: unknown): x is BrowserShortcut {
  if (!x || typeof x !== 'object') return false;
  const s = x as Record<string, unknown>;
  return typeof s.name === 'string' && typeof s.url === 'string';
}

/**
 * 读常用网站。没编辑过就给出厂默认。
 * 脏数据（手改过 localStorage / 旧版本形状）一律丢弃，宁可退回默认也不渲染半坏的列表。
 */
export function readShortcuts(): BrowserShortcut[] {
  try {
    const raw = localStorage.getItem(LS_SHORTCUTS);
    if (!raw) return DEFAULT_SHORTCUTS;
    const arr = JSON.parse(raw);
    if (!Array.isArray(arr)) return DEFAULT_SHORTCUTS;
    const clean: BrowserShortcut[] = arr.filter(isShortcut).map((s) => ({
      name: s.name.slice(0, 24),
      url: s.url,
      color: typeof s.color === 'string' && s.color ? s.color : shortcutColorFor(s.url),
    }));
    return clean;
  } catch (e) {
    console.error('[WebBrowser] 读取常用网站失败:', e);
    return DEFAULT_SHORTCUTS;
  }
}

/** 兼容旧代码的导出名 */
export const BROWSER_SHORTCUTS = DEFAULT_SHORTCUTS;

/** 写常用网站；返回是否成功（隐私模式/配额满会失败，调用方据此提示用户） */
export function writeShortcuts(list: BrowserShortcut[]): boolean {
  try {
    localStorage.setItem(LS_SHORTCUTS, JSON.stringify(list));
    dispatchShortcutsChanged();
    return true;
  } catch (e) {
    console.error('[WebBrowser] 写入常用网站失败:', e);
    return false;
  }
}

export function dispatchShortcutsChanged(): void {
  window.dispatchEvent(new CustomEvent(BROWSER_SHORTCUTS_CHANGED_EVENT));
}
