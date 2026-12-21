// @vitest-environment jsdom
/**
 * T-368 + T-408：设置页「左栏分组 ↔ 主区」是同一套状态，且主区不再有横向 tab 条。
 *
 * T-408（P2-1）把左栏从两节 16 行压成 5 个分组：一级行恒为 5，页面/分区落在
 * 分组自己的 nav 里（收起时不渲染）。所以这里先展开分组，再按 data-* 找行——
 * 不展开就点，点到的是分组行，用例会变成假绿。
 *
 * 四件事：
 * ① 主区 DOM 里**没有** role=tablist/tab（两套导航并存的画面不许回来）；
 * ② 展开后点分区 ⇒ URL 带 ?tab= ⇒ 主区渲染对应分区；
 * ③ 深链 /settings?tab=fonts ⇒ 主区是对应分区，且左栏那一条高亮（只亮一条）；
 * ④ 五个一级分组行是真的（不是把 16 行拆成 5 个「看起来像」的标题）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { App } from 'antd';
import { SIDEBAR_DEFAULT, useLayoutStore } from '@/stores/useLayoutStore';
import { SETTINGS_NAV_GROUPS } from '../settingsNavGroups';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

/* antd 的部分组件（Card/Switch/Grid）会读 matchMedia；jsdom 没有，打个空桩 */
if (!window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
}

vi.mock('../../../api/client', () => ({
  default: {
    get: vi.fn(async () => ({ data: { code: 0, success: true, data: {} } })),
    post: vi.fn(async () => ({ data: { code: 0, success: true, data: {} } })),
  },
}));
vi.mock('../../../hooks/usePageCapability', () => ({ usePageCapability: () => undefined }));
vi.mock('../../../stores/useSettingsStore', () => {
  const state: Record<string, any> = {
    theme: 'light', autoAnalyzeUpTo: 50, autoAnalyzeCloud: false, models: [], currentModelId: null,
    toggleTheme: () => undefined, setAutoAnalyzeUpTo: () => undefined, setAutoAnalyzeCloud: () => undefined,
  };
  const hook: any = () => ({ theme: state.theme, autoAnalyzeUpTo: state.autoAnalyzeUpTo, autoAnalyzeCloud: state.autoAnalyzeCloud });
  hook.getState = () => state;
  hook.setState = () => undefined;
  return { useSettingsStore: hook };
});
vi.mock('@/stores/useInspirationBoxStore', () => ({
  useInspirationBoxStore: (sel: (s: { items: unknown[]; total: number }) => unknown) => sel({ items: [], total: 0 }),
}));
vi.mock('@/components/layout/sidebarViews/NovelExplorerView', () => ({ default: () => null }));
vi.mock('@/components/layout/sidebarViews/ProjectListView', () => ({ default: () => null }));
vi.mock('@/components/layout/sidebarViews/EntriesView', () => ({ default: () => null }));

/* 各分区换成带 testid 的哨兵：只关心「切到了哪一块」 */
vi.mock('@/components/ai/WebSearchSettings', () => ({ WebSearchSettings: () => null }));
vi.mock('@/components/downloader/CookiePanel', () => ({ default: () => null }));
vi.mock('@/components/settings/WorkspaceRootSection', () => ({ WorkspaceRootSection: () => null }));
vi.mock('../TokenSavingsRadar', () => ({ TokenSavingsRadar: () => null }));
vi.mock('../DownloadSettings', () => ({ DownloadSettings: () => null }));
vi.mock('../BrowserDataSection', () => ({ BrowserDataSection: () => null }));
vi.mock('../AssistantModeSettings', () => ({ AssistantModeSettings: () => <div data-testid="section-assistant_mode" /> }));
vi.mock('../MobileSyncSection', () => ({ MobileSyncSection: () => <div data-testid="section-mobile" /> }));
vi.mock('../AgentSecuritySettings', () => ({ AgentSecuritySettings: () => <div data-testid="section-agent_security" /> }));
vi.mock('../MCPSettingsSection', () => ({ MCPSettingsSection: () => <div data-testid="section-mcp" /> }));
vi.mock('../../plugins/Plugins', () => ({ PluginsSettingsSection: () => <div data-testid="section-plugins" /> }));
vi.mock('../BeautyFontSection', () => ({ BeautyFontSection: () => <div data-testid="section-fonts" /> }));
vi.mock('../HealthDiagnostic', () => ({ default: () => <div data-testid="section-health" /> }));
vi.mock('../ArisSettingsSection', () => ({ default: () => <div data-testid="section-aris" /> }));

import Settings from '../Settings';
import SideBar from '@/components/layout/SideBar';

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="path">{location.pathname + location.search}</div>;
}

function renderPage(path: string) {
  useLayoutStore.setState({ sideBarCollapsed: false, sideBarWidth: SIDEBAR_DEFAULT, collapsedSections: {} });
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App>
        <SideBar />
        <Settings />
        <LocationProbe />
      </App>
    </MemoryRouter>,
  );
}

function settingsNav(): HTMLElement {
  return screen.getByRole('navigation', { name: '设置导航' });
}

function topRows(): HTMLElement[] {
  return Array.from(settingsNav().querySelectorAll<HTMLElement>('button[data-settings-section]'));
}

function expandAll(): void { /* 批3：分区导航在设置页内左列，全部直接渲染 */ }

function rowByTabKey(key: string): HTMLElement | undefined {
  return Array.from(settingsNav().querySelectorAll<HTMLElement>('button[data-settings-section]'))
    .find((b) => b.getAttribute('data-settings-section') === key);
}


function activeRows(): HTMLElement[] {
  return Array.from(settingsNav().querySelectorAll<HTMLElement>('button[aria-current="page"]'));
}

beforeEach(() => {
  window.localStorage.clear();
  useLayoutStore.setState({ sideBarCollapsed: false, sideBarWidth: SIDEBAR_DEFAULT, collapsedSections: {} });
});

describe('T-368 设置页：主区不再有横向 tab 条', () => {
  it('DOM 里没有 tablist / tab（两套导航不许并存）', () => {
    renderPage('/settings');
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(screen.queryAllByRole('tab')).toHaveLength(0);
    // 页面标题与说明留着（它们回答「这是哪个页面」）
    expect(screen.getByRole('heading', { name: '通用' })).toBeInTheDocument();
  });
});

describe('批3 设置页内分区导航', () => {
  it('分组小标题齐全，分区行全部直接渲染', () => {
    renderPage('/settings');
    for (const group of SETTINGS_NAV_GROUPS) {
      expect(settingsNav().textContent).toContain(group.label);
    }
    expect(topRows().length).toBe(9);
  });
});

describe('T-368 设置页：左栏点哪块，主区就换哪块', () => {
  const cases = [
    ['助手与权限', 'agent_security'],
    ['MCP外部连接服务', 'mcp'],
    ['健康诊断', 'health'],
    ['Aris 人设与记忆', 'aris'],
  ] as const;

  it.each(cases)('点「%s」⇒ ?tab=%s 且主区渲染该分区', (label, key) => {
    renderPage('/settings');
    expandAll();
    const row = rowByTabKey(key);
    expect(row, label).toBeTruthy();
    fireEvent.click(row as HTMLElement);
    expect(screen.getByTestId('path').textContent).toBe(`/settings?tab=${key}`);
    expect(screen.getByTestId(`section-${key}`)).toBeInTheDocument();
    expect(rowByTabKey(key)).toHaveAttribute('aria-current', 'page');
  });

  it('点「通用」分区行回到 general：主区渲染通用分区', () => {
    renderPage('/settings?tab=agent_security');
    const row = rowByTabKey('general');
    fireEvent.click(row as HTMLElement);
    expect(screen.getByTestId('path').textContent).toBe('/settings?tab=general');
    expect(screen.getByText('通用与分析策略')).toBeInTheDocument();
  });

  it('旧深链 /settings?tab=fonts ⇒ 重定向通用页（字体已并入）+ 左栏只高亮通用', () => {
    renderPage('/settings?tab=fonts');
    expect(screen.getByTestId('section-fonts')).toBeInTheDocument();
    expandAll();
    const active = activeRows();
    expect(active).toHaveLength(1);
    expect(active[0]).toHaveAttribute('data-settings-section', 'general');
  });

  it('落在不存在的 ?tab= 上时夹回「通用」（不留空白主区）', () => {
    renderPage('/settings?tab=nope');
    expect(screen.getByText('通用与分析策略')).toBeInTheDocument();
  });
});

describe('设置页左栏固定（2026-12-20 用户截图：上下滑左栏跟着滑）', () => {
  it('左栏与主区是两个独立滚动窗格，左栏不用 sticky 吸顶', () => {
    const { container } = renderPage('/settings');
    const nav = settingsNav();
    const content = container.querySelector<HTMLElement>('[data-settings-content]');
    expect(content).toBeTruthy();
    // 左栏自身可独立滚动、不是 sticky（sticky 吸住前会随主区滑一段）
    expect(nav.style.overflowY).toBe('auto');
    expect(nav.style.position).not.toBe('sticky');
    // 主区是自己的滚动容器，滚动不带动左栏
    expect(content?.style.overflowY).toBe('auto');
    expect(content?.contains(nav)).toBe(false);
  });
});
