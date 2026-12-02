// @vitest-environment jsdom
/**
 * target=_blank 落到「应用内新标签」的钉子（T-328）
 *
 * 用户要的是「和真正的浏览器一样」：新窗口必须长成应用里的一个新标签（标签条、地址栏、
 * 前进后退都在），不是 Electron 另开的窗口，也不是系统浏览器。链路是三段：
 * 主进程 setWindowOpenHandler → preload 的 onOpenInNewTab → 渲染层开标签。
 * 这里钉后两段：事件到来时必须新增一条 browser 标签，并把网址挂给它。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import '@testing-library/jest-dom/vitest';

vi.mock('@/components/browser/BrowserEngine', () => ({
  default: (props: { sessionId: string; initialUrl?: string }) => (
    <div data-testid="engine" data-session={props.sessionId} data-initial={props.initialUrl ?? ''} />
  ),
}));

import BrowserTab from '../BrowserTab';
import { SHELL_GLOBAL_KEY } from '../shellBridge';
import { openBrowserTabInApp, peekPendingBrowserTabUrl } from '../shellNewTab';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';

beforeEach(() => {
  localStorage.clear();
  useEditorTabsStore.getState().resetTabs();
});

afterEach(() => {
  cleanup();
  delete (window as unknown as Record<string, unknown>)[SHELL_GLOBAL_KEY];
});

describe('应用内新标签', () => {
  it('开标签 = 往标签 store 里加一条 browser 标签，初始网址挂在该标签上', () => {
    const path = openBrowserTabInApp('https://example.com/x', 1700000000000);
    expect(path).toBe('/browser/browser-1700000000000');

    const tabs = useEditorTabsStore.getState().tabs;
    expect(tabs).toHaveLength(1);
    expect(tabs[0]).toMatchObject({
      key: 'browser-1700000000000',
      kind: 'browser',
      id: 'browser-1700000000000',
      path,
    });
    expect(peekPendingBrowserTabUrl('browser-1700000000000')).toBe('https://example.com/x');
  });

  it('主进程发来「新窗口」→ 渲染层开新标签并导航过去（网址带进新标签）', () => {
    let listener: ((url: string) => void) | null = null;
    const off = vi.fn();
    (window as unknown as Record<string, unknown>)[SHELL_GLOBAL_KEY] = {
      kind: 'electron',
      version: '45.2.1',
      onOpenInNewTab: (cb: (url: string) => void) => {
        listener = cb;
        return off;
      },
    };

    render(
      <MemoryRouter initialEntries={['/browser/t1']}>
        <Routes>
          <Route path="/browser/:tabId" element={<BrowserTab />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(document.querySelector('[data-testid="engine"]')).not.toBeNull();
    expect(listener).not.toBeNull();

    act(() => {
      listener?.('https://example.com/new-window');
    });

    const tabs = useEditorTabsStore.getState().tabs;
    const opened = tabs.find((t) => t.kind === 'browser' && t.id !== 't1');
    expect(opened).toBeTruthy();
    expect(peekPendingBrowserTabUrl(opened!.id)).toBe('https://example.com/new-window');

    // 路由已经切到新标签：BrowserEngine 拿到的是带初始网址的那条
    const engines = document.querySelectorAll('[data-testid="engine"]');
    expect(engines).toHaveLength(1);
    expect(engines[0].getAttribute('data-session')).toBe(opened!.id);
    expect(engines[0].getAttribute('data-initial')).toBe('https://example.com/new-window');
  });
});
