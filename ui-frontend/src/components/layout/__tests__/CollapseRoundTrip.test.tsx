// @vitest-environment jsdom
/**
 * 折叠往返：收起 → 展开后，侧栏宽度必须还是用户拖出来的那个值，且开关仍只有一处。
 *
 * 为什么在 MainLayout 层测而不是 SideBar 单测：折叠钮住在侧栏自己身上（T-378 起在头部
 * 右端 / 折叠态 rail 顶部），而「折叠态」同时改的是壳的列宽与侧栏的形态——只有把壳整个
 * 渲染出来才测得到这条回路。Ctrl+B 走的是同一个 toggle，一并钉住，
 * 防止日后有人再写一份快捷键状态。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App } from 'antd';
import MainLayout from '@/layouts/MainLayout';
import { SIDEBAR_DEFAULT, useLayoutStore } from '@/stores/useLayoutStore';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

// 壳的其余重依赖按 ShellWiring.test.tsx 同样的方式桩掉：这里只关心布局开关那条回路
const settingsState = {
  theme: 'dark', toggleTheme: vi.fn(), currentModelId: 'm1', models: [], currentModel: null,
  isReady: false, setCurrentModel: vi.fn(), modelConnectionStatus: {}, modelConnectionErrors: {},
  modelLatency: {}, setModelConnectionStatus: vi.fn(), fetchModels: vi.fn().mockResolvedValue(undefined),
};
vi.mock('@/stores/useSettingsStore', () => ({
  useSettingsStore: (sel?: unknown) => (typeof sel === 'function' ? sel(settingsState) : settingsState),
}));
vi.mock('@/stores/useConnectionStore', () => ({
  useConnectionStore: (sel?: unknown) => {
    const s = {
      isOnline: true, startHeartbeat: vi.fn(), stopHeartbeat: vi.fn(), retryConnection: vi.fn(),
      localStatus: null, localVram: null, cloudStatus: null,
    };
    return typeof sel === 'function' ? sel(s) : s;
  },
}));
vi.mock('@/stores/useInspirationBoxStore', () => ({
  useInspirationBoxStore: (sel: (s: { total: number; fetchList: () => void }) => unknown) => sel({ total: 0, fetchList: vi.fn() }),
}));
vi.mock('@/stores/useGlobalAIAssistantStore', () => ({
  useGlobalAIAssistantStore: (sel?: unknown) => {
    const s = { isOpen: false, sidebarCollapsed: false, panelWidth: 520, toggleOpen: vi.fn() };
    return typeof sel === 'function' ? sel(s) : s;
  },
}));
vi.mock('@/hooks/useAgentSync', () => ({ useAgentSync: () => {} }));
vi.mock('@/components/GlobalAIAssistant', () => ({ default: () => null }));
vi.mock('@/components/DraftPreviewPanel', () => ({ DraftPreviewPanel: () => null }));
vi.mock('@/components/TokenUsagePanel', () => ({ default: () => null }));
vi.mock('@/components/ModelStatusIndicator', () => ({ default: () => null, diagnoseError: () => null }));
vi.mock('@/components/GlobalDownloadBar', () => ({ default: () => null }));
vi.mock('@/components/downloader/DownloadManagerHeader', () => ({ default: () => null }));

function renderShell(path = '/') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App>
        <MainLayout>
          <div>页面哨兵</div>
        </MainLayout>
      </App>
    </MemoryRouter>,
  );
}

describe('侧栏折叠往返', () => {
  beforeEach(() => {
    useLayoutStore.setState({
      sideBarCollapsed: false,
      sideBarWidth: SIDEBAR_DEFAULT,
      collapsedSections: {},
    });
  });

  it('标题栏开关收起 → 展开，宽度还是用户拖出来的值', () => {
    // 300 = 用户拖过的宽度（在 SIDEBAR_MIN/MAX 区间内）
    useLayoutStore.getState().setSideBarWidth(300);
    renderShell('/');

    const toggle = screen.getByLabelText('切换主侧栏');
    fireEvent.click(toggle);
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);
    expect(screen.queryByLabelText('侧边栏')).not.toBeInTheDocument();
    // 折叠后是 56px rail（T-378）：图标常驻，rail 顶部那颗就是回来的入口
    const rail = document.querySelector('aside.ds-side-rail') as HTMLElement;
    expect(rail).not.toBeNull();
    expect(parseFloat(rail.style.width)).toBe(56);
    expect(screen.getByRole('navigation', { name: '活动项' })).toBeInTheDocument();
    expect(screen.getByLabelText('切换主侧栏')).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText('切换主侧栏'));
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);
    expect(screen.getByLabelText('侧边栏')).toHaveStyle({ width: '300px' });
    expect(screen.getByText('页面哨兵')).toBeInTheDocument();
  });

  it('Ctrl+B 与标题栏按钮是同一个 toggle，不额外造第二份折叠状态', () => {
    renderShell('/');
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);

    fireEvent.keyDown(document.body, { key: 'b', ctrlKey: true });
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);
    expect(screen.queryByLabelText('侧边栏')).not.toBeInTheDocument();

    // shiftKey 组合是 VS Code 的「切换辅助侧栏」，主侧栏不吃带修饰键的 B
    fireEvent.keyDown(document.body, { key: 'B', ctrlKey: true, shiftKey: true });
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);

    fireEvent.keyDown(document.body, { key: 'b', ctrlKey: true });
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();

    // 输入焦点里的 Ctrl+B 属于「加粗」/编辑器键位，壳不许抢
    const input = document.createElement('input');
    document.body.appendChild(input);
    fireEvent.keyDown(input, { key: 'b', ctrlKey: true });
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);
    const editable = document.createElement('div');
    // 用属性而不是 el.contentEditable = 'true'：jsdom 不做该属性的反射，赋属性得到的是
    // undefined，夹具就成了假阳性。真实编辑器（tiptap）在 DOM 上就是这个属性。
    editable.setAttribute('contenteditable', 'true');
    document.body.appendChild(editable);
    fireEvent.keyDown(editable, { key: 'b', ctrlKey: true });
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);
    const nested = document.createElement('p');
    editable.appendChild(nested);
    fireEvent.keyDown(nested, { key: 'b', ctrlKey: true });
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);
    input.remove();
    editable.remove();

    // target 是 document 而不是元素时（焦点在文档本身），它没有 closest/isContentEditable，
    // 判断分支不能抛，且仍要走同一个 toggle
    expect(() => fireEvent.keyDown(document, { key: 'b', ctrlKey: true })).not.toThrow();
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);
  });

  it('折叠状态跨「切换视图」保留（它归 store，不归组件本地 state）', () => {
    const { unmount } = renderShell('/');
    fireEvent.click(screen.getByLabelText('切换主侧栏'));
    unmount();
    renderShell('/chapters/42');
    expect(screen.queryByLabelText('侧边栏')).not.toBeInTheDocument();
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);
  });
});
