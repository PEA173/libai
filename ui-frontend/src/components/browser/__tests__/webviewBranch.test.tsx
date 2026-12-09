// @vitest-environment jsdom
/**
 * 两条渲染分支各一条钉子（T-328）
 *
 * 用户的原话是「必须要做到和真正的浏览器一样」，所以桌面壳里页面必须交给真 Chromium
 * （<webview>）自己渲染；而「在系统浏览器里打开 5200」这条老路必须原样保留 ——
 * 它没有 webview 可用，只能继续走后端 canvas 屏幕流。两条分支都得有测试钉住，
 * 否则某天有人「顺手统一」成一个，退化是静默发生的。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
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
import {
  BROWSER_TIP_BACK,
  BROWSER_TIP_FORWARD,
  BROWSER_TIP_RELOAD,
  BROWSER_TIP_STOP,
} from '@/design-system/copy/plainCopy';
import { SHELL_GLOBAL_KEY } from '../shellBridge';
import { resetWebviewPool } from '../webviewPool';

const ADDRESS_PLACEHOLDER = '输入网址或搜索内容';

type ShortcutHandler = (payload: { action: string; keys?: string }) => void;

function installShell(shortcutHandlers?: ShortcutHandler[]) {
  (window as unknown as Record<string, unknown>)[SHELL_GLOBAL_KEY] = {
    kind: 'electron',
    version: '45.2.1',
    onBrowserShortcut: shortcutHandlers
      ? (handler: ShortcutHandler) => {
          shortcutHandlers.push(handler);
          return () => undefined;
        }
      : undefined,
  };
}

/**
 * webview 现在常驻在 body 下的保活层里（不随路由卸载），所以查询要落到 document 上。
 * 找不到就直接抛：这些用例的前提就是「壳分支真的挂了 webview」。
 */
function webviewOf(container: HTMLElement) {
  const el = document.querySelector('webview') ?? container.querySelector('webview');
  if (!el) throw new Error('壳分支没有挂上 webview');
  return el as unknown as Record<string, unknown> & {
    dispatchEvent: (e: Event) => boolean;
    getAttribute: (name: string) => string | null;
    hasAttribute: (name: string) => boolean;
  };
}

beforeEach(() => {
  createMock.mockReset();
  // 永不 resolve：模拟「后端建页还没回来」，让 canvas 分支停在正常渲染态
  createMock.mockImplementation(() => new Promise(() => {}));
  localStorage.clear();
  if (!window.matchMedia) {
    (window as unknown as Record<string, unknown>).matchMedia = () => ({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
      dispatchEvent: () => false,
    });
  }
});

afterEach(() => {
  cleanup();
  // 保活层是模块级单例：不清的话上一个用例的 webview 会被下一个用例查出来
  resetWebviewPool();
  document.body.innerHTML = '';
  delete (window as unknown as Record<string, unknown>)[SHELL_GLOBAL_KEY];
  vi.restoreAllMocks();
});

describe('渲染分支', () => {
  it('web 模式（没有壳标记）→ canvas 屏幕流，且绝不出现 webview', () => {
    const { container } = render(<BrowserEngine sessionId="web-1" />);
    expect(container.querySelector('canvas')).not.toBeNull();
    expect(container.querySelector('webview')).toBeNull();
  });

  it('桌面壳（有壳标记）→ 真 Chromium <webview>，canvas 不再渲染', () => {
    installShell();
    const { container } = render(
      <BrowserEngine sessionId="shell-1" initialUrl="https://example.com/" />,
    );
    const wv = webviewOf(container);
    expect(wv).not.toBeNull();
    expect(container.querySelector('canvas')).toBeNull();
    // 固定分区 = 登录态可持久
    expect(wv?.getAttribute('partition')).toBe('persist:lizui-browser');
    // allowpopups 必须存在：Electron 45 里不写它，target=_blank 的请求不会交到主进程
    // （主进程一律 deny 并转成应用内新标签，所以系统窗口仍然不会弹）
    expect(wv?.hasAttribute('allowpopups')).toBe(true);
    expect(wv?.getAttribute('src')).toBe('https://example.com/');
  });
});

describe('webview 事件 → 地址栏 / 标题 / 前进后退 双向同步', () => {
  it('did-navigate / did-start-loading / page-title-updated 都反映到 UI 上', () => {
    installShell();
    const onTitleChange = vi.fn();
    const { container } = render(
      <BrowserEngine sessionId="shell-2" initialUrl="https://a.example/" onTitleChange={onTitleChange} />,
    );
    const wv = webviewOf(container);
    expect(wv).not.toBeNull();
    // 桩：真机上这些是 Electron 提供的方法，jsdom 里 <webview> 只是未知元素。
    // 标题走可变变量是因为真机语义也一样：事件只是「叫你重新读一遍」，值从 getTitle() 取。
    let title = '示例页面';
    wv.getURL = () => 'https://example.com/path';
    wv.getTitle = () => title;
    wv.canGoBack = () => true;
    wv.canGoForward = () => false;

    act(() => {
      wv.dispatchEvent(new Event('did-navigate'));
    });
    expect((screen.getByPlaceholderText(ADDRESS_PLACEHOLDER) as HTMLInputElement).value).toBe(
      'https://example.com/path',
    );
    expect(screen.getByLabelText(BROWSER_TIP_BACK)).toBeEnabled();
    expect(screen.getByLabelText(BROWSER_TIP_FORWARD)).toBeDisabled();

    // 加载中：刷新按钮换成停止按钮（与真浏览器同一套切换语义）
    act(() => {
      wv.dispatchEvent(new Event('did-start-loading'));
    });
    expect(screen.getByLabelText(BROWSER_TIP_STOP)).toBeInTheDocument();

    act(() => {
      wv.dispatchEvent(new Event('did-stop-loading'));
    });
    expect(screen.queryByLabelText(BROWSER_TIP_STOP)).toBeNull();
    expect(screen.getByLabelText(BROWSER_TIP_RELOAD)).toBeInTheDocument();

    // 标题：标签名跟着网页标题走（Chrome 语义）
    title = '改过的标题';
    act(() => {
      const ev = new Event('page-title-updated');
      (ev as unknown as { title: string }).title = '改过的标题';
      wv.dispatchEvent(ev);
    });
    expect(onTitleChange).toHaveBeenCalledWith('改过的标题');
  });

  it('地址栏回车在桌面壳里直接 loadURL（不经过后端 navigate）', () => {
    installShell();
    const { container } = render(<BrowserEngine sessionId="shell-3" initialUrl="https://a.example/" />);
    const wv = webviewOf(container);
    const loadURL = vi.fn();
    wv.loadURL = loadURL;
    wv.getURL = () => 'https://a.example/';

    const input = screen.getByPlaceholderText(ADDRESS_PLACEHOLDER);
    fireEvent.change(input, { target: { value: 'example.com' } });
    fireEvent.keyDown(input, { key: 'Enter', code: 'Enter' });
    // antd Input 的 onPressEnter 在 keyDown 里触发；本地解析补上 https
    expect(loadURL).toHaveBeenCalledWith('https://example.com');
  });
});

describe('焦点在内嵌页面里时的快捷键（主进程截 → IPC → 渲染层动作）', () => {
  it('focus-address → 地址栏拿到焦点并全选', () => {
    const handlers: ShortcutHandler[] = [];
    installShell(handlers);
    render(<BrowserEngine sessionId="shell-k1" initialUrl="https://a.example/" />);
    expect(handlers).toHaveLength(1);
    const input = screen.getByPlaceholderText(ADDRESS_PLACEHOLDER) as HTMLInputElement;
    act(() => {
      handlers.forEach((h) => h({ action: 'focus-address', keys: 'Ctrl+L' }));
    });
    expect(document.activeElement).toBe(input);
  });

  it('find → 打开网页内查找栏', () => {
    const handlers: ShortcutHandler[] = [];
    installShell(handlers);
    render(<BrowserEngine sessionId="shell-k2" initialUrl="https://a.example/" />);
    expect(screen.queryByPlaceholderText('在网页中查找...')).toBeNull();
    act(() => {
      handlers.forEach((h) => h({ action: 'find', keys: 'Ctrl+F' }));
    });
    expect(screen.getByPlaceholderText('在网页中查找...')).toBeInTheDocument();
  });

  it('不认识的 action 不会把页面搞崩（主进程多发一条也不该有副作用）', () => {
    const handlers: ShortcutHandler[] = [];
    installShell(handlers);
    render(<BrowserEngine sessionId="shell-k3" initialUrl="https://a.example/" />);
    act(() => {
      handlers.forEach((h) => h({ action: 'no-such-action' }));
    });
    expect(screen.getByPlaceholderText(ADDRESS_PLACEHOLDER)).toBeInTheDocument();
  });

  it('切走再切回：同一个 webview 实例被复用（保活，不重新加载）', () => {
    installShell();
    const first = render(<BrowserEngine sessionId="shell-keep" initialUrl="https://keep.example/" />);
    const before = document.querySelector('webview');
    expect(before).not.toBeNull();
    first.unmount();
    // 切走：webview 还在保活层里，只是隐藏
    expect(document.querySelector('webview')).toBe(before);
    const host = before?.closest('[data-lizui-webview-slot]') as HTMLElement | null;
    // Electron <webview> 不能用 display:none（会丢合成表面/白屏）；现行保活是 visibility 隐藏。
    expect(host?.style.display).toBe('block');
    expect(host?.style.visibility).toBe('hidden');
    expect(host?.style.pointerEvents).toBe('none');
    // 切回：还是同一个实例
    render(<BrowserEngine sessionId="shell-keep" />);
    expect(document.querySelector('webview')).toBe(before);
  });
});
