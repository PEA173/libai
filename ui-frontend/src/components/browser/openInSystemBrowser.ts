/**
 * openInSystemBrowser.ts — 用系统默认浏览器（Edge / Chrome）打开当前页，唯一通道
 *
 * 顺序：桌面壳优先走 shell.openExternal（真系统浏览器）；壳拒绝/失败
 * （比如旧壳只放行 https、当前页是 http）再退后端 webbrowser.open 兜底。
 * 网页版（梨白本身就在系统浏览器里）先开新标签，被弹窗拦截再退后端。
 * 只放行 http/https 普通网页；哪条路都没交出去就如实返回失败，不假成功。
 */
import { webBrowserApi } from '@/api/webBrowser';

export type OpenInSystemBrowserResult =
  | { ok: true; via: 'shell' | 'window' | 'backend' }
  | { ok: false; error: string };

export interface OpenInSystemBrowserDeps {
  shellOpen?: ((url: string) => Promise<boolean | void>) | null;
  windowOpen?: ((url: string) => unknown) | null;
  backendOpen?: (url: string) => Promise<unknown>;
}

function defaultShellOpen(): ((url: string) => Promise<boolean | void>) | null {
  if (typeof window === 'undefined') return null;
  const shell = (window as unknown as {
    __LIZUI_SHELL__?: { openExternal?: (url: string) => Promise<boolean | void> };
  }).__LIZUI_SHELL__;
  return typeof shell?.openExternal === 'function' ? shell.openExternal.bind(shell) : null;
}

function errorDetail(err: unknown): string {
  const e = err as { response?: { data?: { detail?: unknown } }; message?: unknown } | null;
  const detail = e?.response?.data?.detail;
  if (typeof detail === 'string' && detail.trim()) return detail.trim();
  if (typeof e?.message === 'string' && e.message.trim()) return e.message.trim();
  return '系统浏览器没接住这个网址';
}

export async function openUrlInSystemBrowser(
  rawUrl: string,
  deps: OpenInSystemBrowserDeps = {},
): Promise<OpenInSystemBrowserResult> {
  const url = String(rawUrl || '').trim();
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return { ok: false, error: '当前地址不是一个能打开的网址，先打开一个网页再试' };
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return { ok: false, error: '这个页面不是普通网页（http/https），没法用系统浏览器打开' };
  }

  const shellOpen = deps.shellOpen !== undefined ? deps.shellOpen : defaultShellOpen();
  if (shellOpen) {
    try {
      const ok = await shellOpen(url);
      if (ok !== false) return { ok: true, via: 'shell' };
      // 壳明确拒绝（旧壳不放行 http 等）：退后端兜底，不直接报失败
    } catch {
      // 同上，退后端
    }
  } else {
    const windowOpen =
      deps.windowOpen !== undefined
        ? deps.windowOpen
        : typeof window !== 'undefined'
          ? (u: string) => window.open(u, '_blank', 'noopener,noreferrer')
          : null;
    if (windowOpen) {
      try {
        if (windowOpen(url)) return { ok: true, via: 'window' };
      } catch {
        // 被拦截等，退后端
      }
    }
  }

  const backendOpen = deps.backendOpen ?? ((u: string) => webBrowserApi.openExternal(u));
  try {
    await backendOpen(url);
    return { ok: true, via: 'backend' };
  } catch (err) {
    return {
      ok: false,
      error: `用系统浏览器打开失败：${errorDetail(err)}。可以复制网址，粘到 Edge / Chrome 里打开`,
    };
  }
}
