// @vitest-environment jsdom
/**
 * 「内置浏览器用着用着自动回到起始页」的回归钉。
 *
 * 实测日志（D:/libai/libai-desktop/data/logs/_shell.log）里反复出现：
 *   [webview] getURL 调用失败: The WebView must be attached to the DOM and the
 *   dom-ready event emitted before this method can be called.
 * 说明 dom-ready 之前读地址会抛。旧实现把这当成「空页面」推给上层，
 * 上层判定「空白页 → 显示起始页」，于是正在看的网页被起始页盖回去。
 *
 * 两条不变量：
 *   1. webview 未就绪时不推空状态；已就绪但读不到地址时沿用上一次真实地址；
 *   2. 本标签打开过网页之后，任何「空状态」都不再把起始页盖回来（只有主动点主页才回）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

const { createMock } = vi.hoisted(() => ({ createMock: vi.fn() }));

vi.mock('@/api/webBrowser', () => ({
  webBrowserApi: {
    create: (...a: unknown[]) => createMock(...a),
    navigate: vi.fn(() => Promise.resolve({ data: {} })),
    back: vi.fn(() => Promise.resolve({ data: {} })),
    forward: vi.fn(() => Promise.resolve({ data: {} })),
    reload: vi.fn(() => Promise.resolve({ data: {} })),
    stop: vi.fn(() => Promise.resolve({ data: {} })),
    still: vi.fn(() => Promise.resolve(null)),
    probe: vi.fn(() => Promise.resolve({ data: { is_url: false } })),
    close: vi.fn(() => Promise.resolve({ data: {} })),
    openExternal: vi.fn(() => Promise.resolve({ data: {} })),
  },
  browserStreamUrl: (id: string) => `ws://test/${id}`,
  browserErrorText: (e: unknown) => String(e),
  toBrowserPageState: (d: unknown) => d,
  addressTargetFor: (_p: unknown, raw: string) => raw,
  bingSearchUrl: (q: string) => `https://www.bing.com/search?q=${encodeURIComponent(q)}`,
  FRAME_HEADER_BYTES: 8,
}));

import BrowserEngine from '../BrowserEngine';
import { SHELL_GLOBAL_KEY } from '../shellBridge';
import {
  BrowserWebviewPool,
  WEBVIEW_LAYER_ID,
} from '../webviewPool';

type WvStub = HTMLElement & Record<string, unknown>;

function installShell() {
  (window as unknown as Record<string, unknown>)[SHELL_GLOBAL_KEY] = {
    kind: 'electron',
    version: '45.2.1',
  };
}

function webviewEl(): WvStub {
  const el = document.querySelector('webview');
  if (!el) throw new Error('壳分支没有挂上 webview');
  return el as unknown as WvStub;
}

/** 给 webview 桩接上 Electron 的同步读取接口（jsdom 的 <webview> 没有任何方法） */
function wireWebview(el: WvStub, url: string | null, title = '示例站点') {
  el.getURL = () => {
    if (url === null) throw new Error('The WebView must be attached to the DOM and the dom-ready event emitted');
    return url;
  };
  el.getTitle = () => title;
  el.canGoBack = () => false;
  el.canGoForward = () => false;
}

function fire(el: WvStub, name: string, init: Record<string, unknown> = {}) {
  const ev = new Event(name);
  Object.assign(ev, init);
  act(() => {
    el.dispatchEvent(ev);
  });
}

beforeEach(() => {
  createMock.mockReset();
  createMock.mockReturnValue(new Promise(() => undefined));
  sessionStorage.clear();
});

afterEach(() => {
  cleanup();
  document.getElementById(WEBVIEW_LAYER_ID)?.remove();
});

describe('池子：未就绪的状态不许推成「空白页」', () => {
  it('dom-ready 之前不推任何状态（读不到地址 ≠ 页面没了）', () => {
    const pool = new BrowserWebviewPool();
    const seen: Array<{ url: string }> = [];
    pool.acquire('t-not-ready', { onState: (s) => seen.push(s as { url: string }) }, 'https://example.com/a');
    expect(seen).toHaveLength(0);
    pool.release('t-not-ready');
  });

  it('已就绪后读不到地址时，沿用上一次真实地址（不把画面打回空白）', () => {
    const pool = new BrowserWebviewPool();
    const seen: Array<{ url: string }> = [];
    const ctl = pool.acquire('t-keep', { onState: (s) => seen.push(s as { url: string }) }, 'https://example.com/a');
    const el = webviewEl();
    wireWebview(el, 'https://example.com/b');
    fire(el, 'dom-ready');
    expect(seen.at(-1)?.url).toBe('https://example.com/b');

    // 模拟崩溃/中止：读地址开始抛，但页面曾经真的是 b
    wireWebview(el, null);
    fire(el, 'did-stop-loading');
    expect(seen.at(-1)?.url).toBe('https://example.com/b');
    expect(ctl).not.toBeNull();
    pool.release('t-keep');
  });
});

describe('池子：常驻层重建后标签要能自己回来', () => {
  it('宿主被移出常驻层后，再取时挂回并重建到「最近一页」，不是初始页', () => {
    const pool = new BrowserWebviewPool();
    pool.acquire('t-heal', { onState: () => undefined }, 'https://example.com/first');
    const el = webviewEl();
    wireWebview(el, 'https://example.com/second');
    fire(el, 'dom-ready');
    fire(el, 'did-stop-loading');

    // 模拟渲染层重载/HMR：整层被换掉
    document.getElementById(WEBVIEW_LAYER_ID)?.remove();

    const seen: Array<{ url: string }> = [];
    pool.acquire('t-heal', { onState: (s) => seen.push(s as { url: string }) }, 'https://example.com/first');
    const host = document.querySelector('[data-lizui-webview-slot="t-heal"]') as HTMLElement;
    expect(host).toBeTruthy();
    expect(host.parentElement?.id).toBe(WEBVIEW_LAYER_ID);
    expect(webviewEl().getAttribute('src')).toBe('https://example.com/second');
    pool.release('t-heal');
  });
});

describe('起始页不再被瞬时空白盖回来', () => {
  it('打开过网页之后，一次读不到地址不会把起始页盖回网页', async () => {
    installShell();
    render(<BrowserEngine sessionId="t-start-page" initialUrl="" onTitleChange={() => undefined} />);
    await waitFor(() => expect(document.querySelector('webview')).toBeTruthy());

    const el = webviewEl();
    wireWebview(el, 'https://example.com/article');
    fire(el, 'dom-ready');
    fire(el, 'did-navigate', { url: 'https://example.com/article' });
    fire(el, 'did-stop-loading');

    // 已打开网页：起始页不在
    await waitFor(() => expect(screen.queryByTestId('browser-start-page')).toBeNull());

    // 一次「读不到地址」的空状态（崩溃、中止、dom-ready 丢失）
    wireWebview(el, null);
    fire(el, 'did-stop-loading');
    expect(screen.queryByTestId('browser-start-page')).toBeNull();

    // 新的一轮加载（loading=true → false）也不许出现
    wireWebview(el, 'https://example.com/article');
    fire(el, 'did-start-loading');
    fire(el, 'did-stop-loading');
    expect(screen.queryByTestId('browser-start-page')).toBeNull();
  });

  it('真正的新标签仍然显示起始页', async () => {
    installShell();
    render(<BrowserEngine sessionId="t-new-tab" initialUrl="" onTitleChange={() => undefined} />);
    await waitFor(() => expect(document.querySelector('webview')).toBeTruthy());
    const el = webviewEl();
    // 空白页没有标题：Chromium 给的就是空串，这里不能塞一个假标题
    wireWebview(el, 'about:blank', '');
    fire(el, 'dom-ready');
    expect(screen.queryByTestId('browser-start-page')).not.toBeNull();
  });

  it('主动点主页仍然回到起始页', async () => {
    installShell();
    render(<BrowserEngine sessionId="t-home" initialUrl="https://example.com/x" onTitleChange={() => undefined} />);
    await waitFor(() => expect(document.querySelector('webview')).toBeTruthy());
    const el = webviewEl();
    wireWebview(el, 'https://example.com/x');
    fire(el, 'dom-ready');
    fire(el, 'did-stop-loading');
    await waitFor(() => expect(screen.queryByTestId('browser-start-page')).toBeNull());

    // 主页按钮：BrowserEngine 会调 controller.loadURL('about:blank')
    const homeBtn = screen.getByRole('button', { name: /回到起始页/ });
    // 真机上 loadURL('about:blank') 会引发一次真实导航；这里按 Electron 的事件序列补上
    wireWebview(el, 'about:blank', '');
    act(() => {
      homeBtn.click();
    });
    fire(el, 'did-navigate', { url: 'about:blank' });
    fire(el, 'did-stop-loading');
    expect(screen.queryByTestId('browser-start-page')).not.toBeNull();
  });
});
