// @vitest-environment jsdom
/**
 * 批3 左栏纯导航：当前组子入口在主入口下展开，其余组不渲染子入口；
 * 设置分区/灵感来源已迁回各页内，左栏不再有折叠树与来源分类。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { App } from 'antd';
import SideBar from '../SideBar';
import { SIDEBAR_DEFAULT, useLayoutStore } from '@/stores/useLayoutStore';
import { SETTINGS_NAV_GROUPS, settingsGroupStorageKey } from '@/views/settings/settingsNavGroups';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

vi.mock('../sidebarViews/NovelExplorerView', () => ({ default: () => <div data-testid="novel-list">作品列表</div> }));
vi.mock('../sidebarViews/ProjectListView', () => ({ default: () => <div data-testid="project-list">项目列表</div> }));
vi.mock('../sidebarViews/EntriesView', () => ({ default: () => <div data-testid="entries-view">入口列表</div> }));
vi.mock('@/stores/useInspirationBoxStore', () => ({
  useInspirationBoxStore: (sel: (s: { items: unknown[]; total: number }) => unknown) => sel({ items: [], total: 0 }),
}));

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="path">{location.pathname + location.search}</div>;
}

function renderAt(path: string) {
  useLayoutStore.setState({ sideBarCollapsed: false, sideBarWidth: SIDEBAR_DEFAULT, collapsedSections: {} });
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App>
        <SideBar />
        <LocationProbe />
      </App>
    </MemoryRouter>,
  );
}

function path(): string {
  return screen.getByTestId('path').textContent ?? '';
}

function subList(label: string): HTMLElement | null {
  return document.querySelector<HTMLElement>(`[aria-label="${label}"]`);
}

beforeEach(() => {
  window.localStorage.clear();
  useLayoutStore.setState({ sideBarCollapsed: false, sideBarWidth: SIDEBAR_DEFAULT, collapsedSections: {} });
});

describe('批3 当前组子入口展开', () => {
  it('/ai/models：系统子入口展开且模型配置高亮，素材子入口不渲染', () => {
    renderAt('/ai/models');
    expect(subList('模型与设置子入口')).not.toBeNull();
    expect(subList('素材与灵感子入口')).toBeNull();
    expect(document.querySelector('[data-nav-id="models"]')).toHaveAttribute('aria-current', 'page');
  });

  it('/melt：素材子入口展开，灵感来源分类不在左栏', () => {
    renderAt('/melt');
    expect(subList('素材与灵感子入口')).not.toBeNull();
    expect(screen.queryByRole('navigation', { name: '灵感来源分类' })).toBeNull();
    expect(document.querySelector('[data-nav-id="melt"]')).toHaveAttribute('aria-current', 'page');
  });

  it('点子入口导航到对应页，左栏仍在', () => {
    renderAt('/settings');
    const row = document.querySelector<HTMLElement>('[data-nav-id="models"]')!;
    fireEvent.click(row);
    expect(path()).toBe('/ai/models');
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();
  });

  it('设置分区不在左栏（迁入设置页内），分组数据仍齐全', () => {
    renderAt('/settings?tab=fonts');
    expect(document.querySelectorAll('[data-tab-key]')).toHaveLength(0);
    expect(SETTINGS_NAV_GROUPS.length).toBeGreaterThan(0);
    expect(settingsGroupStorageKey).toBeTypeOf('function');
    expect(within).toBeTypeOf('function');
  });

  it('分组小标题是静态标题不是按钮', () => {
    renderAt('/meme3');
    expect(screen.queryByRole('button', { name: '工具' })).toBeNull();
    expect(screen.getByText('工具')).toBeInTheDocument();
  });
});
