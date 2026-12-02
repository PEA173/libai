/**
 * shellNewTab.ts — target=_blank 落到「应用内新标签」的那一段
 *
 * 主进程（desktop/main.mjs）拦下 window.open 之后只做一件事：把 url 发回来。
 * 建标签是本应用自己的事 —— 要复用标签条、地址栏、前进后退，就必须走
 * useEditorTabsStore，而不是让 Electron 另开一个窗口。
 *
 * 新标签的初始网址通过 pending 表交给 BrowserTab：标签是「文档」不是路由参数，
 * 把 url 塞进 path 会让 URL 与标签语义打架（path 记的是该对象最近访问位置）。
 */
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';

const pendingInitialUrl = new Map<string, string>();

/** 新标签 id（与 WorkbenchToolbar.handleNewTab 同一口径，避免两套命名） */
export function newBrowserTabId(now = Date.now()): string {
  return `browser-${now}`;
}

/**
 * 开一个应用内浏览器标签，返回它的路由路径。
 * @param url 新标签要打开的网址（空字符串 = 空白新标签页）
 */
export function openBrowserTabInApp(url = '', now = Date.now()): string {
  const id = newBrowserTabId(now);
  const path = `/browser/${id}`;
  if (url) pendingInitialUrl.set(id, url);
  useEditorTabsStore.getState().openTab({
    key: id,
    kind: 'browser',
    id,
    path,
    title: '新标签页',
  });
  return path;
}

/** 预先登记指定标签页的初始网址（供开放平台直达等自定义 tabId 场景使用） */
export function registerPendingBrowserTabUrl(tabId: string, url: string): void {
  if (tabId && url) pendingInitialUrl.set(tabId, url);
}

/** 读新标签的初始网址（保留在表里：StrictMode 会把 effect 跑两次，取走就丢了） */
export function peekPendingBrowserTabUrl(tabId: string): string {
  return pendingInitialUrl.get(tabId) ?? '';
}

const TAB_URLS_STORAGE_KEY = 'libai_browser_tab_urls_v1';
const savedTabUrls = new Map<string, string>();

function readTabUrlMap(): Record<string, string> {
  try {
    const raw = sessionStorage.getItem(TAB_URLS_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, string>) : {};
  } catch {
    return {};
  }
}

/** 记住某浏览器标签当前访问的真实网址，切出再切回时不丢失页面 */
export function saveBrowserTabUrl(tabId: string, url: string): void {
  if (!tabId || !url || url === 'about:blank' || url.startsWith('about:')) return;
  savedTabUrls.set(tabId, url);
  try {
    const map = readTabUrlMap();
    map[tabId] = url;
    sessionStorage.setItem(TAB_URLS_STORAGE_KEY, JSON.stringify(map));
  } catch {
    /* ignore storage quota */
  }
}

export function getSavedBrowserTabUrl(tabId: string): string {
  if (!tabId) return '';
  const mem = savedTabUrls.get(tabId);
  if (mem) return mem;
  const map = readTabUrlMap();
  return typeof map[tabId] === 'string' ? map[tabId] : '';
}

export function clearSavedBrowserTabUrl(tabId: string): void {
  if (!tabId) return;
  savedTabUrls.delete(tabId);
  try {
    const map = readTabUrlMap();
    delete map[tabId];
    sessionStorage.setItem(TAB_URLS_STORAGE_KEY, JSON.stringify(map));
  } catch {
    /* ignore */
  }
}
