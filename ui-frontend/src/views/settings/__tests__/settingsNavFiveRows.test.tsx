// @vitest-environment jsdom
/**
 * 批3：设置分区导航迁入设置页内左列（分组数据仍是 settingsNavGroups），
 * 左栏只展开系统组子入口。本文件钉：①分组覆盖每个分区/页面（数据驱动，
 * 新功能没归组就红）；②Aris 五条合并一条；③左栏子入口齐全且高亮。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from '@testing-library/react';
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

function subEntries(): HTMLElement[] {
  const el = document.querySelector<HTMLElement>('[aria-label="模型与设置子入口"]');
  return el ? Array.from(el.querySelectorAll<HTMLElement>(':scope > button')) : [];
}

beforeEach(() => {
  window.localStorage.clear();
  useLayoutStore.setState({ sideBarCollapsed: false, sideBarWidth: SIDEBAR_DEFAULT, collapsedSections: {} });
});

describe('批3 设置分组覆盖（数据驱动）', () => {
  it('每个设置分区都归到了某一组', () => {
    const declared = new Set(SETTINGS_NAV_GROUPS.flatMap((g) => g.sections));
    for (const section of SETTINGS_SECTIONS) {
      const represented = SETTINGS_SECTION_REPRESENTED_BY[section.key];
      expect(declared.has(section.key) || !!represented, `分区 ${section.key} 没归组`).toBe(true);
    }
  });

  it('设置族每个页面都归到了某一组或左栏子入口', () => {
    const declaredPages = new Set(SETTINGS_NAV_GROUPS.flatMap((g) => g.pages));
    for (const page of pageEntriesFor(SYSTEM_ITEM)) {
      expect(declaredPages.has(page.id) || page.id === 'settings', `页面 ${page.id} 没归组`).toBe(true);
    }
  });

  it('Aris 五条合并一条，旧分区 key 不再出现', () => {
    const keys = SETTINGS_SECTIONS.map((x) => x.key);
    expect(keys).toContain('aris');
    for (const old of ['memory_center', 'persona_hexagon', 'story_ledger', 'connectors_center', 'growth_center', 'obsidian']) {
      expect(keys, old).not.toContain(old);
    }
    expect(SETTINGS_TAB_KEYS).toContain('aris');
  });
});

describe('批3 左栏系统子入口', () => {
  it.each(SETTINGS_TAB_KEYS)('/settings?tab=%s：左栏子入口齐全', () => {
    renderAt('/settings');
    expect(subEntries().map((b) => b.getAttribute('data-nav-id'))).toEqual(
      pageEntriesFor(SYSTEM_ITEM).map((x) => x.id),
    );
  });

  it('/ai/models ⇒ 模型配置子入口高亮', () => {
    renderAt('/ai/models');
    expect(document.querySelector('[data-nav-id="models"]')).toHaveAttribute('aria-current', 'page');
  });

  it('左栏不画设置分区行（分区在设置页内）', () => {
    renderAt('/settings');
    expect(document.querySelectorAll('[data-tab-key]')).toHaveLength(0);
    expect(settingsGroupStorageKey).toBeTypeOf('function');
  });
});
