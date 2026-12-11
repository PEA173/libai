// @vitest-environment jsdom
/**
 * T-341 ①：新标签给的是**起始页**，不是 about:blank
 *
 * 用户看到的三件事都要有证据：
 *   1. 新标签渲染起始页（browser-start-page），标签名不再是 about:blank；
 *   2. 起始页 8 个常用网站逐个可点 → 真的触发导航（断言落到的 URL）；
 *   3. 起始页搜索框回车与地址栏回车走**同一条**解析（断言两次参数一致）。
 *
 * 桌面壳分支才有这个问题：真 Chromium 的 webview 常驻在一层固定覆盖层里（画在
 * React 树之外），起始页 z-index 再高也压不住它 —— 起始页要显示时就必须把 guest
 * 藏起来（pool.host display:none）。这里断言的是那条真实链路，不是组件内部状态。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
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
import { SHELL_GLOBAL_KEY, shellAddressTarget } from '../shellBridge';
import { resetWebviewPool } from '../webviewPool';
import { BROWSER_TIP_ADDRESS, BROWSER_TIP_HOME } from '@/design-system/copy/plainCopy';

/** 出厂默认的 8 个常用网站（browserEvents.DEFAULT_SHORTCUTS 的逐条 URL 与顺序） */
const EIGHT = [
  { name: '百度', url: 'https://www.baidu.com' },
  { name: '知乎', url: 'https://www.zhihu.com' },
  { name: '哔哩哔哩', url: 'https://www.bilibili.com' },
  { name: '微博', url: 'https://weibo.com' },
  { name: '番茄小说', url: 'https://fanqienovel.com' },
  { name: '起点中文', url: 'https://www.qidian.com' },
  { name: '豆瓣', url: 'https://www.douban.com' },
  { name: 'GitHub', url: 'https://github.com' },
];

type WvStub = Record<string, unknown> & { dispatchEvent: (e: Event) => boolean };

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

/** 常驻覆盖层里那个真正的宿主 div（pool 的 host），起始页能不能露出来取决于它藏没藏 */
/**
 * 不变量（T-331 之后的实现）：Electron 的 <webview> **不能**用 display:none 隐藏
 * （合成层会断开，切回白屏），所以「藏起来」= display 保持 block + visibility:hidden
 * + pointer-events:none + 移出视口。断言按这条真实口径写，不再要求 display:none。
 */
function poolHost(): HTMLElement {
  const el = document.querySelector('[data-lizui-webview-slot]');
  if (!el) throw new Error('webview 保活层里没有宿主 div');
  return el as HTMLElement;
}

/** jsdom 不排版：给槽位造一个真矩形，再触发一次尺寸同步，让 pool 真的去写 display */
function forceLayout() {
  const slot = document.querySelector('[data-lizui-webview-host]');
  if (!slot) throw new Error('没有 webview 槽位');
  (slot as HTMLElement).getBoundingClientRect = () =>
    ({ left: 0, top: 0, width: 800, height: 600, right: 800, bottom: 600, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect;
  act(() => {
    window.dispatchEvent(new Event('resize'));
  });
}

function stubPage(url: string, title: string) {
  const wv = webviewEl();
  wv.getURL = () => url;
  wv.getTitle = () => title;
  wv.canGoBack = () => false;
  wv.canGoForward = () => false;
  act(() => {
    wv.dispatchEvent(new Event('did-navigate'));
  });
}

beforeEach(() => {
  createMock.mockReset();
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
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

afterEach(() => {
  cleanup();
  resetWebviewPool();
  document.body.innerHTML = '';
  delete (window as unknown as Record<string, unknown>)[SHELL_GLOBAL_KEY];
  vi.restoreAllMocks();
});

function expectGuestHidden(host: HTMLElement) {
  expect(host.style.visibility, '起始页显示时 guest 必须藏起来').toBe('hidden');
  expect(host.style.pointerEvents).toBe('none');
  expect(host.style.display, '不能用 display:none 藏（Electron 会断开合成层）').toBe('block');
}

describe('a. 新标签渲染起始页，标签名不再是 about:blank', () => {
  it('壳里开新标签 → 起始页在，常驻 guest 被藏起来（否则起始页会被整块盖住）', () => {
    installShell();
    render(<BrowserEngine sessionId="t341-a" />);
    expect(screen.getByTestId('browser-start-page')).toBeInTheDocument();
    forceLayout();
    expectGuestHidden(poolHost());
  });

  it('导航到真网页后 guest 才显示（藏起来不是永久的）', async () => {
    installShell();
    render(<BrowserEngine sessionId="t341-a1" />);
    forceLayout();
    expectGuestHidden(poolHost());

    stubPage('https://www.baidu.com/', '百度一下');
    await waitFor(() => expect(screen.queryByTestId('browser-start-page')).toBeNull());
    forceLayout();
    expect(poolHost().style.display, '不能 display:none，否则 guest 合成层断开').toBe('block');
    expect(poolHost().style.visibility).toBe('visible');
  });

  it('Chromium 给的 about:blank 标题不会被当成标签名', () => {
    installShell();
    const onTitleChange = vi.fn();
    render(<BrowserEngine sessionId="t341-a2" onTitleChange={onTitleChange} />);
    // 真机语义：空白页的 getTitle() 就是字符串 "about:blank"
    stubPage('about:blank', 'about:blank');
    expect(onTitleChange).toHaveBeenCalled();
    const last = onTitleChange.mock.calls.at(-1)?.[0];
    expect(last).not.toBe('about:blank');
    expect(last).toBe('新标签页');
    // 标题没被误当成「有内容」→ 起始页仍是这一页
    expect(screen.getByTestId('browser-start-page')).toBeInTheDocument();
  });
});

describe('b. 起始页 8 个常用网站全部可点 → 真的导航', () => {
  it('逐个点击：断言 data-tile-url 与落到 webview.loadURL 的 URL 一致', () => {
    EIGHT.forEach((site, i) => {
      installShell();
      const view = render(<BrowserEngine sessionId={`t341-b${i}`} />);
      const loadURL = vi.fn();
      webviewEl().loadURL = loadURL;

      const tiles = screen.getAllByTestId('browser-start-tile');
      expect(tiles, '常用网站一共 8 格，少一格就是用户丢了入口').toHaveLength(8);
      expect(tiles[i].getAttribute('data-tile-url')).toBe(site.url);

      fireEvent.click(tiles[i]);
      expect(loadURL, site.name + ' 点了没导航').toHaveBeenCalledTimes(1);
      expect(loadURL).toHaveBeenLastCalledWith(site.url);

      view.unmount();
      resetWebviewPool();
      document.body.innerHTML = '';
    });
  });
});

describe('c. 起始页搜索框回车 = 地址栏回车', () => {
  it('「梨最好食」两次走同一条解析，得到同一个目标网址', async () => {
    installShell();
    render(<BrowserEngine sessionId="t341-c" />);
    const loadURL = vi.fn();
    webviewEl().loadURL = loadURL;

    const input = screen.getByTestId('browser-start-search');
    fireEvent.change(input, { target: { value: '梨最好食' } });
    fireEvent.submit(input.closest('form')!);
    await waitFor(() => expect(loadURL).toHaveBeenCalledTimes(1));
    const fromStartPage = loadURL.mock.calls[0][0];

    const address = screen.getByPlaceholderText(BROWSER_TIP_ADDRESS);
    fireEvent.change(address, { target: { value: '梨最好食' } });
    fireEvent.keyDown(address, { key: 'Enter', code: 'Enter', keyCode: 13 });
    await waitFor(() => expect(loadURL).toHaveBeenCalledTimes(2));

    expect(loadURL.mock.calls[1][0]).toBe(fromStartPage);
    expect(fromStartPage).toBe(shellAddressTarget('梨最好食'));
    expect(fromStartPage).toContain(encodeURIComponent('梨最好食'));
  });

  it('点「主页」回到空白页时起始页接管，且 guest 再次藏起来', async () => {
    installShell();
    render(<BrowserEngine sessionId="t341-c2" initialUrl="https://example.com/" />);
    stubPage('https://example.com/', '示例站');
    await waitFor(() => expect(screen.queryByTestId('browser-start-page')).toBeNull());

    fireEvent.click(screen.getByLabelText(BROWSER_TIP_HOME));
    stubPage('about:blank', 'about:blank');
    await waitFor(() => expect(screen.getByTestId('browser-start-page')).toBeInTheDocument());
    forceLayout();
    expectGuestHidden(poolHost());
  });
});
