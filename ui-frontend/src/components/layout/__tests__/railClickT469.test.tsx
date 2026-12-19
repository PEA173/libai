// @vitest-environment jsdom
/**
 * T-469 ③ · rail 点图标不整列展开（审计 D1-5）
 *
 * 本体 SidebarRoot.tsx:76-80 点面板行只 selectPanel(id)，不展开。
 * 我们的对应面是折叠态 56px rail：点图标 ⇒ 只切选中面板（导航到那一项），折叠态保持。
 * 要展开有它自己的控件：rail 顶部「切换主侧栏」（Tooltip「展开侧栏 (Ctrl+B)」）。
 *
 * 另外钉住「注释里不许再把这条写成本体的语义」——那两处引证是错的（SideBar.tsx /
 * SideBarPanelList.tsx），源码断言防止有人凭旧注释把它改回去。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { App } from 'antd';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import SideBar from '../SideBar';
import { ExplorerHostProvider } from '../ExplorerHost';
import { ACTIVITY_ITEMS } from '@/workspace/activityRegistry';
import { SIDEBAR_DEFAULT, useLayoutStore } from '@/stores/useLayoutStore';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

vi.mock('../sidebarViews/NovelExplorerView', () => ({ default: () => <div data-testid="novel-list">作品列表</div> }));
vi.mock('../sidebarViews/ProjectListView', () => ({ default: () => <div data-testid="project-list">项目列表</div> }));

const inspirationState = { items: [], total: 0 };
vi.mock('@/stores/useInspirationBoxStore', () => ({
  useInspirationBoxStore: (sel: (s: typeof inspirationState) => unknown) => sel(inspirationState),
}));

const SRC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');
function readSource(rel: string): string {
  return readFileSync(path.join(SRC, rel), 'utf8');
}

/** 真实导航（不 mock useNavigate）：选中面板的变化就在 location 上 */
function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname}</div>;
}

function renderCollapsedAt(pathname: string) {
  useLayoutStore.setState({ sideBarCollapsed: true, sideBarWidth: SIDEBAR_DEFAULT, collapsedSections: {} });
  return render(
    <MemoryRouter initialEntries={[pathname]}>
      <App>
        <ExplorerHostProvider>
          <SideBar />
        </ExplorerHostProvider>
        <LocationProbe />
      </App>
    </MemoryRouter>,
  );
}

function rail(): HTMLElement {
  const el = document.querySelector<HTMLElement>('aside.ds-side-rail');
  if (!el) throw new Error('折叠态 rail 不在 DOM 里');
  return el;
}

function railIcon(title: string): HTMLElement {
  const btn = rail().querySelector<HTMLElement>(`button[aria-label="${title}"]`);
  if (!btn) throw new Error(`rail 上没有「${title}」`);
  return btn;
}

const MARKET = ACTIVITY_ITEMS.find((item) => item.title === 'AI 扫榜/排行榜')!;

beforeEach(() => {
  useLayoutStore.setState({ sideBarCollapsed: false });
});

describe('T-469 ③ 折叠态点图标：只切选中面板，不展开', () => {
  it('点 rail 图标 ⇒ collapsed 仍为 true、选中面板变了', () => {
    renderCollapsedAt('/');
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);
    expect(railIcon(MARKET.title).getAttribute('aria-current')).toBe(null);

    fireEvent.click(railIcon(MARKET.title));

    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);
    expect(screen.getByTestId('location').textContent).toBe(MARKET.defaultPath);
    // 选中标记跟着走到刚点的那一项上，图标列原地不动
    expect(document.querySelector('aside.ds-side-rail')).not.toBeNull();
    expect(railIcon(MARKET.title).getAttribute('aria-current')).toBe('page');
  });

  it('已在这一页时再点同一个图标：不重复导航，折叠态也不变（不把 query 冲掉）', () => {
    const start = MARKET.defaultPath!;
    renderCollapsedAt(start);
    fireEvent.click(railIcon(MARKET.title));
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);
    expect(screen.getByTestId('location').textContent).toBe(start);
  });

  it('要展开就点 rail 顶部那颗「切换主侧栏」（唯一展开控件）', () => {
    renderCollapsedAt('/');
    // 先说清楚 rail 图标不是展开入口：点它之后仍然折叠
    fireEvent.click(railIcon(MARKET.title));
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);

    const toggle = screen.getByLabelText('切换主侧栏');
    expect(toggle.closest('.ds-side-rail')).not.toBeNull();
    fireEvent.click(toggle);
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);
    expect(document.querySelector('aside.ds-side-rail')).toBeNull();
  });
});

describe('T-469 ⑤ 错误引证已改成事实描述', () => {
  it('SideBar.tsx 不再把「点图标就展开」说成铁打的语义，且写明谁才是展开控件', () => {
    const src = readSource('components/layout/SideBar.tsx');
    expect(src).not.toContain('本体 rail 的语义就是');
    expect(src).toContain('只切换选中的面板');
    // 展开控件在注释里点名，读者不必猜
    expect(src).toContain('切换主侧栏');
  });

  it('SideBarPanelList.tsx 不再声称「折叠态点面板 = 本体 rail 的语义」', () => {
    const src = readSource('components/layout/SideBarPanelList.tsx');
    expect(src).not.toContain('本体 rail 的语义');
    expect(src).not.toContain('「先回到那一列，再进这一项」');
  });

  it('handleRailClick 里没有 setSideBarCollapsed(false) 这一句（行为靠代码而不是注释保证）', () => {
    const src = readSource('components/layout/SideBar.tsx');
    const body = src.slice(src.indexOf('const handleRailClick'), src.indexOf('if (!showsWorkspacePanelForPath'));
    expect(body).not.toContain('setSideBarCollapsed(false)');
  });
});
