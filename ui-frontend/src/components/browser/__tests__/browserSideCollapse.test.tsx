// @vitest-environment jsdom
/**
 * T-341 ③：内置浏览器的左侧栏默认收起（窄条 + 展开按钮），展开态记在 localStorage
 *
 * 用户的原话：常用网站 / 收藏 / 历史常驻占宽，网页区被挤窄了。
 * 这里钉四件事：默认收起、展开后变宽、localStorage 记住、键盘可达（Tab + Enter/Space）。
 * 顺带钉「收起不能让网页区出现横向滚动」的结构条件（容器裁溢出 + minWidth:0）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@/components/layout/sidebarViews', () => ({
  NovelExplorerView: () => null,
  ProjectListView: () => null,
  EntriesView: () => null,
  BrowserSideView: () => <div data-testid="browser-side-view">常用网站 8</div>,
}));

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

import SideBar from '@/components/layout/SideBar';
import BrowserEngine from '../BrowserEngine';
import { SIDEBAR_DEFAULT, useLayoutStore } from '@/stores/useLayoutStore';
import { BROWSER_SIDE_PANEL_KEY, BROWSER_SIDE_RAIL_WIDTH } from '../browserSidePanel';
import {
  BROWSER_SIDE_COLLAPSE,
  BROWSER_SIDE_EXPAND,
} from '@/design-system/copy/plainCopy';

class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

function renderBrowserShell() {
  useLayoutStore.setState({
    sideBarCollapsed: false,
    sideBarWidth: SIDEBAR_DEFAULT,
    collapsedSections: {},
  });
  return render(
    <MemoryRouter initialEntries={['/browser/t341']}>
      <App>
        <SideBar />
      </App>
    </MemoryRouter>,
  );
}

const railWidth = () => parseFloat(screen.getByTestId('browser-side-rail').style.width);
const asideWidth = () =>
  parseFloat((document.querySelector('aside.ds-side-bar') as HTMLElement).style.width);

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  document.body.innerHTML = '';
  vi.restoreAllMocks();
});

describe('e. 左侧栏默认收起 / 展开后变宽 / localStorage 记住', () => {
  it('首次进浏览器：只有一条窄条，没有整条侧栏', () => {
    renderBrowserShell();
    const rail = screen.getByTestId('browser-side-rail');
    expect(rail).toBeInTheDocument();
    expect(railWidth()).toBe(BROWSER_SIDE_RAIL_WIDTH);
    expect(parseFloat(rail.style.width)).toBeLessThan(SIDEBAR_DEFAULT);
    // 常用网站/收藏/历史没有渲染 —— 常驻占宽正是用户要修的那件事
    expect(screen.queryByTestId('browser-side-view')).toBeNull();
    expect(localStorage.getItem(BROWSER_SIDE_PANEL_KEY)).toBeNull();
  });

  it('点展开 → 侧栏回来、宽度 = 用户设定的侧栏宽、localStorage 记成展开', () => {
    renderBrowserShell();
    fireEvent.click(screen.getByTestId('browser-side-expand'));

    expect(screen.getByTestId('browser-side-view')).toBeInTheDocument();
    expect(screen.queryByTestId('browser-side-rail')).toBeNull();
    expect(asideWidth()).toBe(SIDEBAR_DEFAULT);
    expect(localStorage.getItem(BROWSER_SIDE_PANEL_KEY)).toBe('1');
  });

  it('展开后重新挂载（下次再进浏览器）仍然是展开的', () => {
    const first = renderBrowserShell();
    fireEvent.click(screen.getByTestId('browser-side-expand'));
    first.unmount();
    document.body.innerHTML = '';

    renderBrowserShell();
    expect(screen.queryByTestId('browser-side-rail')).toBeNull();
    expect(screen.getByTestId('browser-side-view')).toBeInTheDocument();
  });

  it('收起后重新挂载回到窄条（记忆是双向的）', () => {
    const first = renderBrowserShell();
    fireEvent.click(screen.getByTestId('browser-side-expand'));
    fireEvent.click(screen.getByTestId('browser-side-collapse'));
    expect(localStorage.getItem(BROWSER_SIDE_PANEL_KEY)).toBe('0');
    expect(screen.getByTestId('browser-side-rail')).toBeInTheDocument();

    first.unmount();
    document.body.innerHTML = '';
    renderBrowserShell();
    expect(screen.getByTestId('browser-side-rail')).toBeInTheDocument();
  });
});

describe('f. 收起/展开后网页区宽度变化正确，且没有横向溢出', () => {
  it('两种状态的侧栏宽度差 = 让给网页区的那部分宽度', () => {
    const first = renderBrowserShell();
    const collapsed = railWidth();
    fireEvent.click(screen.getByTestId('browser-side-expand'));
    const expanded = asideWidth();

    expect(collapsed).toBe(BROWSER_SIDE_RAIL_WIDTH);
    expect(expanded).toBe(SIDEBAR_DEFAULT);
    expect(expanded - collapsed).toBe(SIDEBAR_DEFAULT - BROWSER_SIDE_RAIL_WIDTH);
    expect(expanded).toBeGreaterThan(collapsed);
    first.unmount();
  });

  it('窄条自己不撑宽（overflow 裁掉），网页容器也裁溢出 + 可收缩', () => {
    renderBrowserShell();
    const rail = screen.getByTestId('browser-side-rail');
    expect(rail.style.overflow).toBe('hidden');
    // flex:none —— 宽度只由自己那一份决定，不会被内容撑大
    expect(rail.style.flexShrink).toBe('0');
    expect(rail.style.flexGrow).toBe('0');
    expect(rail.style.width).toBe(`${BROWSER_SIDE_RAIL_WIDTH}px`);

    cleanup();
    document.body.innerHTML = '';
    render(<BrowserEngine sessionId="t341-f" />);
    const page = screen.getByTestId('browser-page');
    expect(page.style.overflow, '网页区必须裁溢出，不许出现横向滚动').toBe('hidden');
    expect(page.style.minWidth, '不设 minWidth 的 flex 子项会把自己撑得比容器还宽').toBe('0px');
  });
});

describe('g. 键盘可达：Tab 能到按钮，Enter / Space 能切换', () => {
  it('窄条上的按钮是原生 button（可被 Tab 聚焦），按 Enter 就展开', () => {
    renderBrowserShell();
    const expand = screen.getByTestId('browser-side-expand');
    expect(expand.tagName).toBe('BUTTON');
    expect(expand).toHaveAttribute('aria-expanded', 'false');
    expect(expand.getAttribute('tabindex')).not.toBe('-1');
    expect(expand.getAttribute('aria-label')).toBe(BROWSER_SIDE_EXPAND);

    expand.focus();
    expect(expand).toHaveFocus();
    fireEvent.keyDown(expand, { key: 'Enter' });

    expect(screen.getByTestId('browser-side-view')).toBeInTheDocument();
    expect(localStorage.getItem(BROWSER_SIDE_PANEL_KEY)).toBe('1');
  });

  it('展开后按 Space 收起', () => {
    renderBrowserShell();
    fireEvent.click(screen.getByTestId('browser-side-expand'));

    const collapse = screen.getByTestId('browser-side-collapse');
    expect(collapse).toHaveAttribute('aria-expanded', 'true');
    expect(collapse.getAttribute('aria-label')).toBe(BROWSER_SIDE_COLLAPSE);
    fireEvent.keyDown(collapse, { key: ' ' });

    expect(screen.getByTestId('browser-side-rail')).toBeInTheDocument();
    expect(localStorage.getItem(BROWSER_SIDE_PANEL_KEY)).toBe('0');
  });
});
