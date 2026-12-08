/**
 * shellBridge.ts — 「现在是不是桌面壳里」的唯一判据
 *
 * 桌面壳（desktop/preload.mjs）只往页面注入一个对象：window.__LIZUI_SHELL__。
 * 内置浏览器据此二选一：
 *   - 有标记 → <webview>（真 Chromium：选中复制、右键菜单、PDF、视频、输入法都原生）
 *   - 没标记（用户在系统浏览器里打开 5200）→ 保留原来的 canvas 屏幕流方案，不删不改
 *
 * 这一层不 import 任何后端 api：壳检测要能在纯 jsdom 里跑，测试才好钉。
 * 地址栏解析（shellAddressTarget）放在这里也是同一个原因 —— 它是纯函数。
 */
import { bingSearchUrl } from '@/api/webBrowser';

export const SHELL_GLOBAL_KEY = '__LIZUI_SHELL__';

/** 壳读取站点登录态的结果（只有白名单站点才可能 ok=true） */
export interface SiteCookieResult {
  ok?: boolean;
  cookie?: string;
  count?: number;
  error?: string;
}

export interface LizuiShellBridge {
  kind: 'electron';
  /** Electron 版本号（preload 从 process.versions 读，页面拿不到 process） */
  version?: string;
  /** 主进程拦下 target=_blank 后回调；返回取消订阅函数 */
  onOpenInNewTab?: (handler: (url: string) => void) => (() => void) | void;
  /** 主进程截到浏览器快捷键（焦点在内嵌页面里时）后回调动作；返回取消订阅函数 */
  onBrowserShortcut?: (
    handler: (payload: { action: string; keys?: string }) => void,
  ) => (() => void) | void;
  /** 读取指定站点的登录 Cookie（仅壳内白名单站点；扫码登录自动保存用） */
  getSiteCookie?: (url: string) => Promise<SiteCookieResult>;
}

/** 读出壳注入的桥对象；不是 Electron 就是 null（web 模式必须拿到 null） */
export function readShellBridge(
  holder: unknown = typeof window === 'undefined' ? undefined : window,
): LizuiShellBridge | null {
  const target = holder as Record<string, unknown> | undefined;
  const bridge = target?.[SHELL_GLOBAL_KEY] as Partial<LizuiShellBridge> | undefined;
  if (!bridge || typeof bridge !== 'object' || bridge.kind !== 'electron') return null;
  return bridge as LizuiShellBridge;
}

export function isElectronShell(): boolean {
  return readShellBridge() !== null;
}

/** 订阅「主进程要求开应用内新标签」；web 模式下是无副作用的空订阅 */
export function subscribeShellOpenInNewTab(handler: (url: string) => void): () => void {
  const bridge = readShellBridge();
  if (!bridge?.onOpenInNewTab) return () => undefined;
  const off = bridge.onOpenInNewTab(handler);
  return typeof off === 'function' ? off : () => undefined;
}

/** 订阅「主进程截到浏览器快捷键」；web 模式下是无副作用的空订阅 */
export function subscribeShellBrowserShortcut(
  handler: (payload: { action: string; keys: string }) => void,
): () => void {
  const bridge = readShellBridge();
  if (!bridge?.onBrowserShortcut) return () => undefined;
  const off = bridge.onBrowserShortcut((payload) => {
    if (!payload || typeof payload.action !== 'string') return;
    handler({ action: payload.action, keys: payload.keys ?? '' });
  });
  return typeof off === 'function' ? off : () => undefined;
}

const HAS_SCHEME = /^[a-z][a-z0-9+.-]*:\/\//i;
const BROWSER_INTERNAL = /^(about|data|blob):/i;
const HOST_LIKE =
  /^(localhost|\d{1,3}(\.\d{1,3}){3}|\[[0-9a-f:]+\]|[a-z0-9-]+(\.[a-z0-9-]+)+)(:\d+)?([/?#]|$)/i;
const LOCAL_HOST = /^(localhost|127\.|\[::1\])/i;

/**
 * 地址栏输入 → 目标网址（桌面壳用）。
 *
 * web 模式下这一步由后端 probe 判定（它能看响应头）；桌面壳没有后端页面可用，
 * 只能在本地按「有没有协议 / 像不像主机名」粗判，剩下的交给 Chromium 自己纠错。
 * 判错的代价只是「打开失败」，比把 127.0.0.1:5200 当搜索词更可接受。
 */
export function shellAddressTarget(raw: string): string {
  const text = raw.trim();
  if (!text) return '';
  if (HAS_SCHEME.test(text)) return text;
  if (BROWSER_INTERNAL.test(text)) return text;
  if (!HOST_LIKE.test(text)) return bingSearchUrl(text);
  return `${LOCAL_HOST.test(text) ? 'http' : 'https'}://${text}`;
}
