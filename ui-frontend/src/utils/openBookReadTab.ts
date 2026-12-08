import type { NavigateFunction } from 'react-router-dom';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';
import { registerPendingBrowserTabUrl } from '@/components/browser/shellNewTab';

export interface OpenBookReadOptions {
  bookId: string;
  title?: string;
  chapter?: number;
  /** 番茄短故事没有网页阅读器章节通道，直接打开官方作品页（含“开始阅读”入口） */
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
 * - 番茄小说、七猫小说：走应用内阅读器通道（/read/:bookId）
 * - 起点中文网、飞卢小说、晋江文学城、知乎盐言故事：在内置浏览器直接跳转对应原平台书籍页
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

  // 知乎盐言故事 → 精确直达原文/专栏/章节页（含中长篇 manuscript?business_id=... 与短篇 paid_column/section）
  if (/^(yanyan|zhihu_yanyan)_/i.test(cleanId)) {
    const rawId = cleanId.replace(/^(yanyan|zhihu_yanyan)_/i, '').trim();
    const q = title && title !== '在线阅读' ? encodeURIComponent(title) : '';
    const secMatch = rawId.match(/^(\d+)_(\d+)$/);
    const colMatch = rawId.match(/^col_(\d+)$/);
    const msMatch = rawId.match(/^ms_(\d+)$/) || rawId.match(/^(\d{10,})$/);
    const targetUrl = secMatch
      ? `https://www.zhihu.com/market/paid_column/${secMatch[1]}/section/${secMatch[2]}`
      : colMatch
        ? `https://www.zhihu.com/market/paid_column/${colMatch[1]}`
        : msMatch
          ? `https://www.zhihu.com/market/manuscript?business_id=${msMatch[1]}&is_mid_long=true&sku_type=paid_column`
          : q
            ? `https://www.zhihu.com/search?type=km_general&q=${q}`
            : 'https://story.zhihu.com/';
    return openPlatformInBrowserTab(navigate, `browser-${safeTabSuffix}`, targetUrl, `盐言 · ${title}`, returnTo);
  }

  // 番茄短故事 → 官方作品页（网页端 /reader/<bookId> 对短故事没有目录，作品页可直达阅读）
  if (options.preferWebPage && /^\d{10,}$/.test(cleanId)) {
    return openPlatformInBrowserTab(
      navigate,
      `browser-${safeTabSuffix}`,
      `https://fanqienovel.com/page/${cleanId}`,
      `番茄 · ${title}`,
      returnTo,
    );
  }

  // 番茄小说 & 七猫小说 → 走应用内阅读标签页（/read/:bookId）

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
