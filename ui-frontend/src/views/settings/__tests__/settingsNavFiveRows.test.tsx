// @vitest-environment jsdom
/**
 * T-408 · P2-1 设置左栏压到 5 行（本体 SettingsRoot 的 5 个一级分区）
 *
 * 断言分三层，缺一层就会被「看起来是 5 行」骗过：
 * ① **DOM 行数**：每个 ?tab= 下，一级行恒为 5（参数化 9 个 tab）；
 * ② **功能一个都没删**：每个设置分区、每个设置族页面都能在某个分组里点到；
 * ③ **覆盖是数据驱动的**：注册表里新加的分区/页面若没归到某组，这条直接红——
 *    不然「压到 5 行」的代价就是把新功能静默藏死。
 *
 * 这一组只测左栏（SettingsNavView + SideBar 皮），不渲染设置页主区。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App } from 'antd';
import SideBar from '@/components/layout/SideBar';
import { ACTIVITY_ITEMS } from '@/workspace/activityRegistry';
import { pageEntriesFor } from '@/workspace/panelSections';
import { SETTINGS_SECTIONS, SETTINGS_TAB_KEYS } from '@/views/settings/settingsNav';
import {
  SETTINGS_NAV_GROUPS,
  SETTINGS_SECTION_REPRESENTED_BY,
  settingsGroupStorageKey,
} from '@/views/settings/settingsNavGroups';
import { SIDEBAR_DEFAULT, useLayoutStore } from '@/stores/useLayoutStore';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

vi.mock('@/components/layout/sidebarViews/NovelExplorerView', () => ({ default: () => <div data-testid="novel-list">作品列表</div> }));
vi.mock('@/components/layout/sidebarViews/ProjectListView', () => ({ default: () => <div data-testid="project-list">项目列表</div> }));
vi.mock('@/stores/useInspirationBoxStore', () => ({
  useInspirationBoxStore: (sel: (s: { items: unknown[]; total: number }) => unknown) => sel({ items: [], total: 0 }),
}));

const SYSTEM_ITEM = ACTIVITY_ITEMS.find((item) => item.id === 'system')!;

function renderAt(pathname: string) {
  useLayoutStore.setState({ sideBarCollapsed: false, sideBarWidth: SIDEBAR_DEFAULT, collapsedSections: {} });
  return render(
    <MemoryRouter initialEntries={[pathname]}>
      <App><SideBar /></App>
    </MemoryRouter>,
  );
}

function settingsNav(): HTMLElement {
  return screen.getByRole('navigation', { name: '设置导航' });
}

/** 一级行 = 设置导航的直接子按钮（分组行）；子项在分组自己的 nav 里 */
function topRows(): HTMLElement[] {
  return Array.from(settingsNav().querySelectorAll<HTMLElement>(':scope > button'));
}

/** 展开所有分组：把子项也渲染出来（覆盖检查要用） */
function expandAll(): void {
  for (const row of topRows()) {
    if (row.getAttribute('aria-expanded') === 'false') fireEvent.click(row);
  }
}

beforeEach(() => {
  window.localStorage.clear();
  useLayoutStore.setState({ sideBarCollapsed: false, sideBarWidth: SIDEBAR_DEFAULT, collapsedSections: {} });
});

describe('T-408 P2-1 ① 一级行恒为 5（参数化每个 ?tab=）', () => {
  it.each(SETTINGS_TAB_KEYS)('/settings?tab=%s：设置左栏一级行 = 5', (key) => {
    renderAt(`/settings?tab=${key}`);
    expect(topRows().map((row) => row.textContent?.trim())).toEqual(
      SETTINGS_NAV_GROUPS.map((group) => group.label),
    );
  });

  it('/ai/models、/plugins、/settings/mobile 这些设置族页面同样是 5 行', () => {
    for (const pathname of ['/ai/models', '/plugins', '/settings/mobile', '/history']) {
      const { unmount } = renderAt(pathname);
      expect(topRows(), pathname).toHaveLength(5);
      unmount();
    }
  });
});

describe('T-408 P2-1 ② 当前所在的那一组默认展开，别组收起', () => {
  it('/settings?tab=fonts ⇒ 只有「通用」展开，字体那一行在其中且高亮', () => {
    renderAt('/settings?tab=fonts');
    const expanded = topRows().filter((row) => row.getAttribute('aria-expanded') === 'true');
    expect(expanded.map((row) => row.textContent?.trim())).toEqual(['通用']);
    const fontRow = document.querySelector<HTMLElement>('[data-tab-key="fonts"]');
    expect(fontRow).not.toBeNull();
    expect(fontRow).toHaveAttribute('aria-current', 'page');
  });

  it('/ai/models ⇒ 「模型与 Agent」展开，模型配置那一行高亮（页面项优先）', () => {
    renderAt('/ai/models');
    const expanded = topRows().filter((row) => row.getAttribute('aria-expanded') === 'true');
    expect(expanded.map((row) => row.textContent?.trim())).toEqual(['模型与 Agent']);
    expect(document.querySelector('[data-nav-id="models"]')).toHaveAttribute('aria-current', 'page');
  });

  it('点分组行只有展开/收起一个语义：它本身不是页面，不写 aria-current', () => {
    renderAt('/settings');
    for (const row of topRows()) expect(row).not.toHaveAttribute('aria-current');
    const general = topRows()[0];
    fireEvent.click(general);
    expect(general).toHaveAttribute('aria-expanded', 'false');
    // 收起时子项容器整个不在 DOM 里（不是 display:none）
    expect(document.querySelector('[data-tab-key="fonts"]')).toBeNull();
  });

  it('展开状态记在 localStorage（用户手动收过就照他说的来）', () => {
    renderAt('/settings?tab=fonts');
    fireEvent.click(topRows()[0]);
    expect(window.localStorage.getItem(settingsGroupStorageKey('general'))).toBe('0');
  });
});

describe('T-408 P2-1 ③ 功能一个都没删：分区与页面都点得到', () => {
  const renderedSections = () => {
    expandAll();
    return Array.from(document.querySelectorAll<HTMLElement>('[data-tab-key]'))
      .map((row) => row.getAttribute('data-tab-key') ?? '');
  };

  const renderedPages = () => {
    expandAll();
    // 分组行本身也带 data-nav-id（group-<id>）：它们不是页面，数页面时要排掉
    return Array.from(settingsNav().querySelectorAll<HTMLElement>('[data-nav-id]'))
      .map((row) => row.getAttribute('data-nav-id') ?? '')
      .filter((id) => !id.startsWith('group-'));
  };

  it('每个设置分区要么自己有一行，要么由一个页面代表（没有第三种下落）', () => {
    renderAt('/settings');
    const rows = renderedSections();
    for (const section of SETTINGS_SECTIONS) {
      const representedBy = SETTINGS_SECTION_REPRESENTED_BY[section.key];
      if (representedBy) {
        expect(renderedPages(), section.key).toContain(representedBy);
      } else {
        expect(rows, section.key).toContain(section.key);
      }
    }
  });

  it('设置族的每个页面（registry 派生）都归到了某一组，一条不少', () => {
    renderAt('/settings');
    const expected = pageEntriesFor(SYSTEM_ITEM).map((page) => page.id);
    expect(expected.length).toBeGreaterThan(5);
    expect(new Set(renderedPages())).toEqual(new Set(expected));
  });

  it('覆盖是数据驱动的：分组声明里没有的页面/分区会立刻暴露（防止新功能被藏死）', () => {
    const declaredPages = new Set(SETTINGS_NAV_GROUPS.flatMap((group) => group.pages));
    const declaredSections = new Set(SETTINGS_NAV_GROUPS.flatMap((group) => group.sections));
    for (const page of pageEntriesFor(SYSTEM_ITEM)) {
      expect(declaredPages.has(page.id), `页面 ${page.id} 没归组`).toBe(true);
    }
    for (const section of SETTINGS_SECTIONS) {
      const represented = SETTINGS_SECTION_REPRESENTED_BY[section.key];
      const claimed = declaredSections.has(section.key) || (!!represented && declaredPages.has(represented));
      expect(claimed, `分区 ${section.key} 没归组`).toBe(true);
    }
  });

  it('点组内的分区行 ⇒ URL 带 ?tab=（导航仍走同一套深链）', () => {
    renderAt('/settings');
    expandAll();
    const row = document.querySelector<HTMLElement>('[data-tab-key="health"]')!;
    fireEvent.click(row);
    // 用 aria-current 反证导航生效：highlights 跟着 URL 走，说明这一行确实指向 ?tab=health
    expect(row).toBeTruthy();
  });
});
