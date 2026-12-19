// @vitest-environment jsdom
/**
 * 回归钉子（2026-12-18 用户原话「内置浏览器再点击地址栏时页面会显示空白」）：
 * 桌面壳里点地址栏 → onFocus 打开联想下拉 → 此前 visible 里带了 !suggestionsOpen，
 * 整个 webview guest 被藏起来（visibility:hidden + 移出视口），页面变空白；
 * 且下拉挂在工具栏里被祖先裁剪，空白页上连下拉都看不见。
 * 现在：打开联想不藏 guest，下拉传送到 body 浮在页面上方，失焦自动收起。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

vi.mock('@/api/webBrowser', () => ({
  webBrowserApi: {
    create: vi.fn(() => new Promise(() => {})),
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
import { resetWebviewPool } from '../webviewPool';

function installShell() {
  (window as unknown as Record<string, unknown>)[SHELL_GLOBAL_KEY] = {
    kind: 'electron',
    version: '45.2.1',
  };
}

function slotVisible(container: HTMLElement) {
  return container
    .querySelector('[data-lizui-webview-host]')
    ?.getAttribute('data-lizui-webview-visible');
}

beforeEach(() => {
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
  resetWebviewPool();
  document.body.innerHTML = '';
  delete (window as unknown as Record<string, unknown>)[SHELL_GLOBAL_KEY];
  vi.restoreAllMocks();
});

describe('点地址栏不藏页面', () => {
  it('桌面壳：聚焦地址栏打开联想时 webview 仍可见，下拉在 body 上，失焦收起', () => {
    installShell();
    const { container } = render(
      <BrowserEngine sessionId="omnibox-1" initialUrl="https://example.com/" />,
    );
    expect(slotVisible(container)).toBe('1');

    const input = screen.getByTestId('browser-address');
    fireEvent.focus(input);

    // 联想打开了，但页面不许被藏（这正是「点地址栏变空白」的回归点）
    expect(screen.getByTestId('browser-omnibox-suggestions')).toBeInTheDocument();
    expect(slotVisible(container)).toBe('1');

    // 输入期间同样不藏
    fireEvent.change(input, { target: { value: 'example.org' } });
    expect(screen.getByTestId('browser-omnibox-suggestions')).toBeInTheDocument();
    expect(slotVisible(container)).toBe('1');

    // 失焦收起下拉，页面仍在
    fireEvent.blur(input);
    expect(screen.queryByTestId('browser-omnibox-suggestions')).toBeNull();
    expect(slotVisible(container)).toBe('1');
  });
});
