// @vitest-environment jsdom
/**
 * 左栏「父节点 + 子项」是**折叠树**，不是常驻清单（T-368 立，T-408 改形）。
 *
 * 用户原话：「树状功能区，要点击对应的功能后再显示，而不是一直挂在这，且不是隐藏，
 * 是点击这个功能，然后显示」。所以断言比「看不见」更硬：
 * - 收起时子项容器**根本不在 DOM 里**（不是 display:none，不留占位）；
 * - 父项 aria-expanded / aria-controls 成对；
 * - 点父项＝展开/收起（收起后页面不变）；
 * - 展开状态记在 localStorage：刷新后仍按用户的意愿。
 *
 * T-408（P2-1）后设置左栏的一级是**5 个分组**（本体一级也只有 5 行）：
 * 「系统设置」那个既展开又导航的父节点被拆掉了——分组只负责展开，
 * 页面/分区各自是一行，点击语义不再两件事挤在一起。
 *
 * 设置与素材用**同一套折叠规则**，所以用例参数化覆盖两处，不许一处折叠一处常驻。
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

function parentRow(navName: string, navId: string): HTMLElement {
  const nav = screen.getByRole('navigation', { name: navName });
  const row = within(nav).getAllByRole('button').find((b) => b.getAttribute('data-nav-id') === navId);
  if (!row) throw new Error(`没找到父项 ${navId}`);
  return row as HTMLElement;
}

/** 设置分组行（T-408）：一级 5 行，navId = group-<id> */
function settingsGroupRow(groupId: string): HTMLElement {
  return parentRow('设置导航', `group-${groupId}`);
}

const MATERIALS_STORAGE_KEY = 'ds-left-nav:inspiration-sources';

beforeEach(() => {
  window.localStorage.clear();
  useLayoutStore.setState({ sideBarCollapsed: false, sideBarWidth: SIDEBAR_DEFAULT, collapsedSections: {} });
});

describe('a. 不在本组页面上 ⇒ 子项不渲染（不是隐藏）', () => {
  it('/ai/models：「模型与 Agent」这一组默认展开（当前页就在里面），全 DOM 只有一个子项容器', () => {
    renderAt('/ai/models');
    expect(document.querySelectorAll('.ds-side-nav-children')).toHaveLength(1);
    const groupRow = settingsGroupRow('model-agent');
    expect(groupRow).toHaveAttribute('aria-expanded', 'true');
    expect(groupRow).toHaveAttribute('aria-controls');
    // 隔壁组仍然收起，且它的子项容器根本不在 DOM 里
    expect(settingsGroupRow('diagnostics')).toHaveAttribute('aria-expanded', 'false');
    expect(settingsGroupRow('diagnostics')).not.toHaveAttribute('aria-controls');
  });

  it('/melt：灵感来源分类不渲染（素材那一层没变）', () => {
    renderAt('/melt');
    expect(screen.queryByRole('navigation', { name: '灵感来源分类' })).toBeNull();
  });
});

describe('b/c. 点父项 ⇒ 展开；再点 ⇒ 收起且停在原页', () => {
  it('设置：/ai/models 点「历史与诊断」⇒ 子项出现，页面不动（分组不是页面）', () => {
    renderAt('/ai/models');
    fireEvent.click(settingsGroupRow('diagnostics'));
    expect(path()).toBe('/ai/models');
    const group = settingsGroupRow('diagnostics');
    expect(group).toHaveAttribute('aria-expanded', 'true');
    const sections = screen.getByRole('navigation', { name: '历史与诊断设置项' });
    expect(within(sections).getAllByRole('button').length).toBeGreaterThan(0);
  });

  it('设置：再点一次 ⇒ 子项收起，页面仍是原页', () => {
    renderAt('/ai/models');
    fireEvent.click(settingsGroupRow('diagnostics'));
    fireEvent.click(settingsGroupRow('diagnostics'));
    expect(path()).toBe('/ai/models');
    expect(screen.queryByRole('navigation', { name: '历史与诊断设置项' })).toBeNull();
  });

  it('素材：/melt 点「灵感暂存箱」⇒ 来源子项出现 + 进 /inspirations；再点收起', () => {
    renderAt('/melt');
    fireEvent.click(parentRow('素材功能', 'inspiration'));
    expect(path()).toBe('/inspirations');
    expect(screen.getByRole('navigation', { name: '灵感来源分类' })).toBeInTheDocument();
    fireEvent.click(parentRow('素材功能', 'inspiration'));
    expect(path()).toBe('/inspirations');
    expect(screen.queryByRole('navigation', { name: '灵感来源分类' })).toBeNull();
  });
});

describe('d. 子项高亮随 ?tab= / ?source= 变化', () => {
  it('设置：深链 ?tab=fonts ⇒ 字体高亮且只高亮一条', () => {
    renderAt('/settings?tab=fonts');
    const nav = screen.getByRole('navigation', { name: '设置导航' });
    const active = within(nav).getAllByRole('button').filter((b) => b.getAttribute('aria-current') === 'page');
    expect(active).toHaveLength(1);
    expect(active[0]).toHaveAttribute('data-tab-key', 'fonts');
  });

  it('素材：?source=ranking ⇒ 对应来源高亮', () => {
    renderAt('/inspirations?source=ranking');
    const nav = screen.getByRole('navigation', { name: '灵感来源分类' });
    const active = within(nav).getAllByRole('button').filter((b) => b.getAttribute('aria-current') === 'page');
    expect(active).toHaveLength(1);
    expect(active[0]).toHaveAttribute('data-source', 'ranking');
  });
});

describe('e. 展开状态刷新后保持（localStorage）', () => {
  it('在 /settings 手动收起「通用」，重新挂载后仍然是收起的', () => {
    const first = renderAt('/settings');
    expect(screen.getByRole('navigation', { name: '通用设置项' })).toBeInTheDocument();
    fireEvent.click(settingsGroupRow('general'));
    expect(screen.queryByRole('navigation', { name: '通用设置项' })).toBeNull();
    expect(window.localStorage.getItem(settingsGroupStorageKey('general'))).toBe('0');
    first.unmount();

    renderAt('/settings');
    expect(settingsGroupRow('general')).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('navigation', { name: '通用设置项' })).toBeNull();
  });

  it('素材的来源折叠状态同样记在 localStorage', () => {
    renderAt('/inspirations');
    fireEvent.click(parentRow('素材功能', 'inspiration'));
    expect(window.localStorage.getItem(MATERIALS_STORAGE_KEY)).toBe('0');
  });
});

describe('g. 收起时子项容器不占位（DOM 里没有，不是高度 0）', () => {
  it('展开时有容器与 id 锚点，收起后两者一起消失', () => {
    renderAt('/settings');
    const container = document.querySelector('.ds-side-nav-children');
    expect(container).not.toBeNull();
    expect(container?.id).toBeTruthy();
    expect(settingsGroupRow('general').getAttribute('aria-controls')).toBe(container?.id);

    fireEvent.click(settingsGroupRow('general'));
    expect(document.querySelector('.ds-side-nav-children')).toBeNull();
    expect(document.getElementById((container as HTMLElement).id)).toBeNull();
  });
});

describe('h. 一级分组顺序 = SETTINGS_NAV_GROUPS（本体一级 5 行）', () => {
  it('设置导航的直接子行与数据声明同序，且只有当前那一组渲染子项容器', () => {
    renderAt('/settings');
    const nav = screen.getByRole('navigation', { name: '设置导航' });
    const own = Array.from(nav.querySelectorAll<HTMLElement>(':scope > button'));
    expect(own.map((row) => row.getAttribute('data-nav-id'))).toEqual(
      SETTINGS_NAV_GROUPS.map((group) => `group-${group.id}`),
    );
    expect(document.querySelectorAll('.ds-side-nav-children')).toHaveLength(1);
  });
});

describe('分组标题是静态标题', () => {
  it('素材：「功能」不是按钮', () => {
    renderAt('/meme3');
    expect(screen.queryByRole('button', { name: '功能' })).toBeNull();
    expect(screen.getByText('功能')).toBeInTheDocument();
  });

  it('设置左栏不再有「页面」这个静态节标题（它是 5 个分组，不是两节清单）', () => {
    renderAt('/settings');
    expect(screen.queryByText('页面')).toBeNull();
  });
});
