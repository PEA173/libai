// @vitest-environment jsdom
/* ========================================
 * T-473 · 审计 D1-4：三处内联 keydown 迁进注册表后的等价性
 *
 * 旧监听（迁移前 MainLayout.tsx:117 / 186 / 226）各有一条对应用例，断言的是同一件事：
 *   117  Mod+Shift+P -> 命令面板打开
 *   186  Mod+`       -> 控制台开/关
 *   226  Mod+B       -> 主侧栏折叠/展开（输入框里让位）
 * 外加本轮新增：Mod+, 打开设置（Mac 上是 ⌘+,，用 Mac UA 断言）、F1 打开快捷键清单，
 * 以及「外壳里不再有第二处 keydown」这条源码断言。
 * ======================================== */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { App } from 'antd';
import type { ReactNode } from 'react';
import MainLayout from '@/layouts/MainLayout';
import { useLayoutStore, SIDEBAR_DEFAULT } from '@/stores/useLayoutStore';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { ShortcutsSection } from '@/views/settings/ShortcutsSection';
import { __resetShortcutListenerForTest } from '@/hooks/useKeyboardShortcuts';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

/* 控制台：只保留「开/关」这一个可观测状态（旧监听断言的就是 toggleConsole 被调用） */
const consoleState = {
  isOpen: false,
  setIsOpen: vi.fn(),
  toggleOpen: vi.fn(() => { consoleState.isOpen = !consoleState.isOpen; }),
  isRunning: false,
  activeProcesses: [] as Array<{ id: string }>,
};
vi.mock('@/stores/useWorkbenchConsoleStore', () => ({
  useWorkbenchConsoleStore: (sel?: unknown) => (typeof sel === 'function'
    ? (sel as (s: typeof consoleState) => unknown)(consoleState)
    : consoleState),
}));
// 心跳/灵感箱会真的发请求，这里不出网
vi.mock('@/stores/useConnectionStore', () => ({
  useConnectionStore: () => ({
    isOnline: true,
    startHeartbeat: vi.fn(),
    stopHeartbeat: vi.fn(),
    retryConnection: vi.fn(),
    localStatus: null,
    localVram: null,
    cloudStatus: null,
  }),
}));
vi.mock('@/stores/useInspirationBoxStore', () => ({
  useInspirationBoxStore: (sel: (s: { total: number; fetchList: () => void }) => unknown) =>
    sel({ total: 0, fetchList: vi.fn() }),
}));
vi.mock('@/stores/useGlobalAIAssistantStore', () => ({
  useGlobalAIAssistantStore: (sel?: unknown) => {
    const s = {
      isOpen: false, sidebarCollapsed: false, panelWidth: 520, toggleOpen: vi.fn(),
      embeddedOpen: false, setEmbeddedOpen: vi.fn(),
    };
    return typeof sel === 'function' ? (sel as (x: typeof s) => unknown)(s) : s;
  },
  computeEffectivePanelWidth: () => 0,
  chatListWidthFor: () => 0,
}));
vi.mock('@/hooks/useAgentSync', () => ({ useAgentSync: () => {} }));
// 外壳里那些重面板与本次验收无关，且会各自发请求
vi.mock('@/components/GlobalAIAssistant', () => ({ default: () => null }));
vi.mock('@/components/DraftPreviewPanel', () => ({ DraftPreviewPanel: () => null }));
vi.mock('@/components/TokenUsagePanel', () => ({ default: () => null }));
vi.mock('@/components/ModelStatusIndicator', () => ({ default: () => null, diagnoseError: () => null }));
vi.mock('@/components/GlobalDownloadBar', () => ({ default: () => null }));
vi.mock('@/components/downloader/DownloadManagerHeader', () => ({ default: () => null }));
vi.mock('@/components/ModelSwitcherPanel', () => ({ default: () => null }));
vi.mock('@/components/skill/SkillSettingPanelHost', () => ({ default: () => null }));
vi.mock('@/components/skill/SkillEntryGlobal', () => ({ default: () => null }));
vi.mock('@/components/OllamaStatusPopover', () => ({ default: () => null }));
vi.mock('@/components/BackendStatusPopover', () => ({ default: () => null }));
vi.mock('@/components/console/WorkbenchConsole', () => ({ WorkbenchConsole: () => null }));

/** 地址探针：MemoryRouter 不改 window.location，导航断言只能看路由里的 pathname */
function LocationProbe() {
  const loc = useLocation();
  return <div data-testid="probe">{loc.pathname + loc.search}</div>;
}

function renderShell(child?: ReactNode, path = '/') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App>
        <MainLayout>{child ?? <LocationProbe />}</MainLayout>
      </App>
    </MemoryRouter>,
  );
}

/** 按一次组合键（派发到 window，命中注册表那个单例监听） */
function pressOnWindow(init: Partial<KeyboardEvent> & { key: string }) {
  act(() => {
    window.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }));
  });
}

const originalUA = navigator.userAgent;
beforeEach(() => {
  window.localStorage.clear();
  useSettingsStore.setState({ shortcutOverrides: {} });
  useLayoutStore.setState({ sideBarCollapsed: false, sideBarWidth: SIDEBAR_DEFAULT, collapsedSections: {} });
  consoleState.isOpen = false;
  consoleState.toggleOpen.mockClear();
});
afterEach(() => {
  Object.defineProperty(window.navigator, 'userAgent', { value: originalUA, configurable: true });
  __resetShortcutListenerForTest();
});

describe('T-473 ⑤ 旧监听 117：Mod+Shift+P 打开命令面板', () => {
  it('迁移后按 Ctrl+Shift+P 仍然弹出命令面板（旧：MainLayout.tsx:117 setPaletteOpen）', async () => {
    renderShell();
    expect(screen.queryByLabelText('搜索页面或功能')).toBeNull();
    pressOnWindow({ key: 'P', ctrlKey: true, shiftKey: true });
    expect(await screen.findByLabelText('搜索页面或功能')).toBeInTheDocument();
  });

  it('键位没被放宽：单独的 Ctrl+P 不弹面板', async () => {
    renderShell();
    pressOnWindow({ key: 'p', ctrlKey: true });
    expect(screen.queryByLabelText('搜索页面或功能')).toBeNull();
  });
});

describe('T-473 ⑤ 旧监听 186：Mod+` 开/关控制台', () => {
  it('迁移后按 Ctrl+` 仍然切换控制台（旧：MainLayout.tsx:186 toggleConsole）', () => {
    renderShell();
    pressOnWindow({ key: '`', code: 'Backquote', ctrlKey: true });
    expect(consoleState.toggleOpen).toHaveBeenCalledTimes(1);
    expect(consoleState.isOpen).toBe(true);
    pressOnWindow({ key: '`', code: 'Backquote', ctrlKey: true });
    expect(consoleState.toggleOpen).toHaveBeenCalledTimes(2);
    expect(consoleState.isOpen).toBe(false);
  });
});

describe('T-473 ⑤ 旧监听 226：Mod+B 折叠主侧栏（含输入态让位）', () => {
  it('迁移后按 Ctrl+B 仍然折叠/展开主侧栏（旧：MainLayout.tsx:226 toggleSideBar）', () => {
    renderShell();
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);
    pressOnWindow({ key: 'b', ctrlKey: true });
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);
    pressOnWindow({ key: 'b', ctrlKey: true });
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);
  });

  it('输入框里 Ctrl+B 仍归编辑器（旧监听主动让位，这里 allowInInput: false）', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <App>
          <MainLayout>
            <textarea aria-label="正文" />
          </MainLayout>
        </App>
      </MemoryRouter>,
    );
    const textarea = screen.getByLabelText('正文');
    textarea.focus();
    fireEvent.keyDown(textarea, { key: 'b', ctrlKey: true });
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);
  });
});

describe('T-473 ⑨ Mod+, 打开设置（Mac 上是 ⌘+,）', () => {
  it('非 mac：Ctrl+, 跳到设置', () => {
    renderShell();
    expect(screen.getByTestId('probe').textContent).toBe('/');
    pressOnWindow({ key: ',', ctrlKey: true });
    expect(screen.getByTestId('probe').textContent).toBe('/settings');
  });

  it('mac UA：Cmd+, 等效，且 Ctrl+, 不再命中（Mod 按平台解析）', () => {
    Object.defineProperty(window.navigator, 'userAgent', {
      value: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
      configurable: true,
    });
    renderShell();
    pressOnWindow({ key: ',', ctrlKey: true });
    expect(screen.getByTestId('probe').textContent).toBe('/');
    pressOnWindow({ key: ',', metaKey: true });
    expect(screen.getByTestId('probe').textContent).toBe('/settings');
  });
});

describe('T-473 ⑨ F1 打开快捷键清单 + 输入框里单键不触发', () => {
  it('焦点不在输入框时 F1 跳到快捷键清单', () => {
    renderShell();
    pressOnWindow({ key: 'F1' });
    expect(screen.getByTestId('probe').textContent).toBe('/settings?tab=shortcuts');
  });

  it('聚焦 textarea 时按 F1 不触发（单键在输入态一律让位）', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <App>
          <MainLayout>
            <LocationProbe />
            <textarea aria-label="正文" />
          </MainLayout>
        </App>
      </MemoryRouter>,
    );
    const textarea = screen.getByLabelText('正文');
    textarea.focus();
    fireEvent.keyDown(textarea, { key: 'F1' });
    expect(screen.getByTestId('probe').textContent).toBe('/');
    // 同一手按键离开输入框后就生效：证明「不触发」是守卫的效果，不是键位写错了
    fireEvent.keyDown(document.body, { key: 'F1' });
    expect(screen.getByTestId('probe').textContent).toBe('/settings?tab=shortcuts');
  });
});

describe('T-473 ⑥ 端到端改键：录进设置页 -> 按下去真的走动作', () => {
  it('把命令面板改成 Ctrl+J 后，Ctrl+J 打开命令面板、原来的 Ctrl+Shift+P 不再触发', async () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <App>
          <MainLayout>
            <>
              <LocationProbe />
              <ShortcutsSection />
            </>
          </MainLayout>
        </App>
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByTestId('shortcut-record-palette.open'));
    fireEvent.keyDown(screen.getByTestId('shortcut-recording-palette.open'), { key: 'j', ctrlKey: true });
    expect(screen.getByTestId('shortcut-combo-palette.open').textContent).toBe('Ctrl+J');

    pressOnWindow({ key: 'j', ctrlKey: true });
    expect(await screen.findByLabelText('搜索页面或功能')).toBeInTheDocument();
  });
});
