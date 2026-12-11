import type { NavigateFunction } from 'react-router-dom';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';
import { registerPendingBrowserTabUrl } from '@/components/browser/shellNewTab';

/** 盐言 ID 与官方 URL 的唯一映射：col_/ms_/col_section 三种形态。 */
export function buildYanyanSourceUrl(rawId: string, title = ''): string {
  const raw = String(rawId || '').replace(/^(yanyan|zhihu_yanyan)_/i, '').trim();
  const q = title && title !== '在线阅读' ? encodeURIComponent(title) : '';
  const sec = raw.match(/^(\d+)_(\d+)$/);
  const col = raw.match(/^col_(\d+)$/i);
  const ms = raw.match(/^ms_(\d+)$/i);
  if (sec) return `https://www.zhihu.com/market/paid_column/${sec[1]}/section/${sec[2]}`;
  if (col) return `https://www.zhihu.com/market/paid_column/${col[1]}`;
  if (ms) {
    return `https://www.zhihu.com/market/manuscript?business_id=${ms[1]}&is_mid_long=true&sku_type=paid_column`;
  }
  return q ? `https://www.zhihu.com/search?type=content&q=${q}` : 'https://story.zhihu.com/';
}

/**
 * 这个外链是否必须交给「系统默认浏览器」而不是应用内浏览器标签。
 *
 * 知乎（含盐言 / 盐选 / story.zhihu.com）属于此列，原因是实测的：
 *   · 应用内浏览器没有用户自己浏览器的知乎登录态与已购记录，正文/购买状态都读不到；
 *   · 同一个 paid_column 链接在应用内标签里常落到移动版或半截页，连「登录」「购买」
 *     这类按钮都点不完整 —— 用户看到的就是「不是知乎，是个残缺网页」。
 * 交给系统默认浏览器 = 用户平时用的那个知乎网页版，登录、购买、阅读都正常。
 *
 * 只按**主机名**判定，不按字符串包含（`zhihu.com.evil.cn` 不算，`evil.cn/?u=zhihu.com` 也不算）。
 */
export function shouldOpenInSystemBrowser(url: string): boolean {
  try {
    const host = new URL(String(url || '')).hostname.toLowerCase();
    return host === 'zhihu.com' || host.endsWith('.zhihu.com');
  } catch {
    return false;
  }
}

export interface OpenBookReadOptions {
  bookId: string;
  title?: string;
  chapter?: number;
  /** @deprecated 短故事已验证可走同一套官方目录/在线正文接口，保留字段仅兼容旧调用 */
  preferWebPage?: boolean;
}

/**
 * 打开内置浏览器标签并直达指定平台网址（通过 pendingInitialUrl 注入初始 URL，
 * 确保 BrowserTab 挂载后立即加载目标页面，不再出现空白新标签页）。
 */
function openPlatformInBrowserTab(
  navigate: NavigateFunction,
  tabId: string,
  targetUrl: string,
  tabTitle: string,
  returnTo?: string,
): boolean {
  registerPendingBrowserTabUrl(tabId, targetUrl);
  const browserPath = `/browser/${tabId}`;
  useEditorTabsStore.getState().openTab({
    key: tabId,
    kind: 'browser',
    id: tabId,
    path: browserPath,
    title: tabTitle,
    returnTo,
  });
  navigate(browserPath);
  return true;
}

/**
 * 打开一本小说的阅读入口：
 * - 番茄小说、七猫小说、知乎盐言故事：走应用内阅读器通道（/read/:bookId）
 * - 起点中文网、飞卢小说、晋江文学城：在内置浏览器直接跳转对应原平台书籍页
 */
export function openBookReadTab(
  navigate: NavigateFunction,
  options: OpenBookReadOptions,
): boolean {
  const cleanId = String(options.bookId || '').replace(/^fanqie_/, '').trim();
  if (!cleanId) return false;

  const title = (options.title || '').trim() || '在线阅读';

  // 记录跳转前的页面路径，关闭阅读页（无论点页内返回/× 还是点顶部标签 ×）时自动回到原页
  let returnTo: string | undefined;
  if (typeof window !== 'undefined') {
    const cur = `${window.location.pathname || ''}${window.location.search || ''}`;
    if (cur && !cur.startsWith('/read/') && !cur.startsWith('/browser/')) {
      returnTo = cur;
    }
  }

  const safeTabSuffix = cleanId.replace(/[^a-zA-Z0-9_-]/g, '_');

  // 起点中文网 → 内置浏览器直达原平台书籍页
  if (/^qidian_/i.test(cleanId)) {
    const rawId = cleanId.replace(/^qidian_/i, '');
    const targetUrl = /^\d+$/.test(rawId)
      ? `https://www.qidian.com/book/${rawId}/`
      : title !== '在线阅读'
        ? `https://www.qidian.com/so/${encodeURIComponent(title)}.html`
        : 'https://www.qidian.com/';
    return openPlatformInBrowserTab(navigate, `browser-${safeTabSuffix}`, targetUrl, `起点 · ${title}`, returnTo);
  }

  // 飞卢小说 → 内置浏览器直达原平台书籍页
  if (/^faloo_/i.test(cleanId)) {
    const rawId = cleanId.replace(/^faloo_/i, '');
    const targetUrl = /^\d+$/.test(rawId)
      ? `https://b.faloo.com/${rawId}.html`
      : title !== '在线阅读'
        ? `https://b.faloo.com/l/0/1.html?k=${encodeURIComponent(title)}`
        : 'https://b.faloo.com/';
    return openPlatformInBrowserTab(navigate, `browser-${safeTabSuffix}`, targetUrl, `飞卢 · ${title}`, returnTo);
  }

  // 晋江文学城 → 内置浏览器直达原平台书籍页
  if (/^jjwxc_/i.test(cleanId)) {
    const rawId = cleanId.replace(/^jjwxc_/i, '');
    const targetUrl = /^\d+$/.test(rawId)
      ? `https://www.jjwxc.net/onebook.php?novelid=${rawId}`
      : title !== '在线阅读'
        ? `https://www.jjwxc.net/search.php?kw=${encodeURIComponent(title)}&t=1`
        : 'https://www.jjwxc.net/';
    return openPlatformInBrowserTab(navigate, `browser-${safeTabSuffix}`, targetUrl, `晋江 · ${title}`, returnTo);
  }

  // 盐言故事也进入应用内阅读页；受会员/登录保护时由阅读器展示简介、权限说明和官方原文入口，
  // 不再无条件强制跳知乎网页。官方 URL 仍可通过 buildYanyanSourceUrl 精确生成。

  // 番茄小说（含短故事）& 七猫小说 → 应用内阅读标签页。
  // 短故事的 book_id 与 first_chapter_item_id 不同，但目录接口能返回唯一章节，
  // 不能把 book_id 当 reader item_id 直接拼 /reader/<book_id>。

  // 外部平台原始网页只有在显式传入平台前缀时才走浏览器；纯数字一律视为番茄 book_id。

  const params = new URLSearchParams();
  if (title) params.set('title', title);
  if (options.chapter && options.chapter > 1) params.set('chapter', String(options.chapter));
  const qs = params.toString();
  const path = `/read/${encodeURIComponent(cleanId)}${qs ? `?${qs}` : ''}`;
  const key = `page:/read/${cleanId}`;

  useEditorTabsStore.getState().openTab({
    key,
    kind: 'page',
    id: `/read/${cleanId}`,
    path,
    title: `阅读 · ${title}`,
    returnTo,
  });
  navigate(path);
  return true;
}
