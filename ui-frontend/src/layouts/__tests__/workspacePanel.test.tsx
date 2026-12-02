// @vitest-environment jsdom
/**
 * 左侧工作区面板按页显隐（T-207 立、T-378 翻牌）。
 *
 * 本文件钉三件事，其余都交给真实浏览器（jsdom 不做布局，getBoundingClientRect 恒为 0）：
 * ① **默认 show**（T-378）：只有显式声明 workspacePanel: 'hide' 的活动项才不出列——
 *    本体把左侧栏当成一条常驻的全局列，点面板只换中间主区（ui-layout/service.ts:15-36）；
 * ② 判定是**声明驱动**的：显/隐逐个活动项比对 ACTIVITY_ITEMS，而不是在测试里抄一份名单——
 *    抄一份，产品改一个词就要改两处，改漏就是这条用例自己说谎；
 * ③ 列可以消失的唯一正当理由自己要被钉住：今天没有任何一页声明 hide
 *    （/browser/* 不走这根轴，它有自己的一套面板）。
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { App } from 'antd';
import type { ReactNode } from 'react';
import MainLayout from '@/layouts/MainLayout';
import {
  ACTIVITY_ITEMS,
  showsWorkspacePanel,
  showsWorkspacePanelForPath,
  type ActivityItem,
} from '@/workspace/activityRegistry';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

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
    const s = { isOpen: false, sidebarCollapsed: false, panelWidth: 520, toggleOpen: vi.fn(), embeddedOpen: false, setEmbeddedOpen: vi.fn() };
    return typeof sel === 'function' ? sel(s) : s;
  },
  computeEffectivePanelWidth: () => 0,
  chatListWidthFor: () => 0,
}));
vi.mock('@/hooks/useAgentSync', () => ({ useAgentSync: () => {} }));
vi.mock('@/components/GlobalAIAssistant', () => ({ default: () => null }));
vi.mock('@/components/DraftPreviewPanel', () => ({ DraftPreviewPanel: () => null }));
vi.mock('@/components/TokenUsagePanel', () => ({ default: () => null }));
vi.mock('@/components/ModelStatusIndicator', () => ({ default: () => null, diagnoseError: () => null }));
vi.mock('@/components/GlobalDownloadBar', () => ({ default: () => null }));
vi.mock('@/components/downloader/DownloadManagerHeader', () => ({ default: () => null }));
// 侧栏正文的四个视图各拉一堆 store/api；本文件只关心「面板在不在」，正文内容替换成哨兵
vi.mock('@/components/layout/sidebarViews', () => ({
  NovelExplorerView: () => <div data-testid="novel-list">作品列表</div>,
  ProjectListView: () => <div data-testid="project-list">项目列表</div>,
  EntriesView: () => <div data-testid="entries-view">入口列表</div>,
  BrowserSideView: () => <div data-testid="browser-side">浏览器面板</div>,
  // T-368：导航型正文（设置分区 / 素材功能+来源），内容在别处有专门用例
  SettingsNavView: () => <div data-testid="settings-nav">设置导航</div>,
  MaterialsNavView: () => <div data-testid="materials-nav">素材导航</div>,
}));

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="path">{location.pathname}</div>;
}

function renderShell(path: string, child: ReactNode = <div>页面哨兵</div>) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App>
        <MainLayout>{child}</MainLayout>
        <LocationProbe />
      </App>
    </MemoryRouter>,
  );
}

afterEach(() => { vi.restoreAllMocks(); });

/** 活动项 → 代表地址（用 defaultPath；没主地址的用第一个前缀） */
function samplePathOf(item: ActivityItem): string {
  return item.defaultPath ?? item.pathPrefixes[0];
}

describe('T-378 左侧工作区面板：默认 show', () => {
  it('未声明 workspacePanel 的活动项 ⇒ 面板显示（T-378 反转 T-207 的默认值）', () => {
    const undeclared: ActivityItem = {
      id: 'synthetic-undeclared',
      title: '没表态的活动项',
      icon: 'book',
      filledIcon: 'filled-book',
      zone: 'top',
      sideView: 'entries',
      pathPrefixes: ['/synthetic'],
    };
    expect(undeclared.workspacePanel).toBeUndefined();
    expect(showsWorkspacePanel(undeclared)).toBe(true);
  });

  it('显式声明 hide 的活动项 ⇒ 不渲染（沉浸式画布才配用这一档）', () => {
    const hidden: ActivityItem = {
      id: 'synthetic-hidden',
      title: '显式隐藏的活动项',
      icon: 'book',
      filledIcon: 'filled-book',
      zone: 'top',
      sideView: 'entries',
      workspacePanel: 'hide',
      pathPrefixes: ['/synthetic-hidden'],
    };
    expect(showsWorkspacePanel(hidden)).toBe(false);
  });

  it('没有活动项归属（undefined）⇒ 隐藏', () => {
    expect(showsWorkspacePanel(undefined)).toBe(false);
  });

  it('W0（sideView: none）与 workspacePanel: show 并存时仍然隐藏：两条规则同结论', () => {
    const w0: ActivityItem = {
      id: 'synthetic-w0',
      title: 'W0 项',
      icon: 'book',
      filledIcon: 'filled-book',
      zone: 'top',
      sideView: 'none',
      workspacePanel: 'show',
      pathPrefixes: ['/synthetic-w0'],
    };
    expect(showsWorkspacePanel(w0)).toBe(false);
  });
});

describe('T-207 逐页判定（声明驱动，不抄名单）', () => {
  it('今天没有任何活动项声明 hide：功能页一页都不许把左栏丢掉', () => {
    // 这条是「常驻化」的正面判据：清单为空才说明没有一页还在偷偷 return null。
    expect(ACTIVITY_ITEMS.filter((item) => !showsWorkspacePanel(item))).toEqual([]);
  });

  it('每个活动项：面板照常渲染（回归：别把编辑器/书架的树误伤）', () => {
    const shown = ACTIVITY_ITEMS.filter(showsWorkspacePanel);
    /* 七条全在：作品（作品树/章节树）、孵化（项目树）、封面/扫榜/漫剧（各自的 nav）、
       素材（功能 + 来源）、设置（页面 + 分区）。
       声明驱动：这里只比 id，不去数页面。 */
    expect(shown.map((i) => i.id)).toEqual(['novels', 'incubation', 'cover', 'market', 'drama', 'materials', 'system']);
    for (const item of shown) {
      const { unmount } = renderShell(samplePathOf(item));
      expect(screen.getByLabelText('侧边栏'), `${item.id} 该有侧栏`).toBeInTheDocument();
      unmount();
    }
  });

  it('扫榜页 /market：DOM 里有工作区面板，头部写它自己的名字（T-378）', () => {
    renderShell('/market');
    expect(document.querySelector('.ds-side-bar')).not.toBeNull();
    expect(document.querySelector('.ds-side-bar-header')?.textContent).toContain('AI 扫榜');
    // 正文换成这一组的 nav（本文件把四个正文视图都换成了哨兵）
    expect(screen.getByTestId('entries-view')).toBeInTheDocument();
  });

  /* T-368：设置族（/settings、模型配置、技能管理、插件、历史对话、本地推理引擎、手机访问）
     反过来**必须**有面板——左栏「页面」一节把这些地址都列出来了，点进去却没有左栏
     就是用户报的「进入后左侧栏就没了」。它们的正文断言在
     components/layout/__tests__/panelNavSections.test.tsx（按 registry 逐条覆盖）。 */
  it('设置族页面仍然有面板（T-368 反转 T-207 的旧判定）', () => {
    for (const path of ['/settings', '/settings/local-engine', '/history', '/ai/models', '/ai/skills', '/plugins', '/settings/mobile']) {
      const { unmount } = renderShell(path);
      expect(document.querySelector('.ds-side-bar'), path).not.toBeNull();
      unmount();
    }
  });

  it('扫榜 / 封面 / 漫剧：这一族从 hide 翻成 show，左栏在且正文是各自的 nav（b，T-378 反转）', () => {
    for (const path of ['/market', '/cover', '/creative/drama']) {
      const { unmount } = renderShell(path);
      expect(document.querySelector('.ds-side-bar'), path).not.toBeNull();
      expect(screen.getByTestId('entries-view'), path).toBeInTheDocument();
      unmount();
    }
  });

  it('作品页与章节编辑器：面板仍在（c，回归）', () => {
    renderShell('/');
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();
    expect(screen.getByTestId('novel-list')).toBeInTheDocument();
    renderShell('/chapters/bridge-42');
    expect(screen.getAllByLabelText('侧边栏').length).toBeGreaterThan(0);
  });

  it('折叠钮住在侧栏里（头部右端），标题栏不再留第二颗（e，T-378）', () => {
    // 原先它在顶栏：面板隐藏的页面就出现「点不动的开关」。现在开关随侧栏一起显隐，
    // 位置也回到本体的 logoRow 右端。
    const market = renderShell('/market');
    const toggle = screen.getByLabelText('切换主侧栏');
    expect(toggle.closest('aside')).not.toBeNull();
    expect(toggle.closest('header')).toBeNull();
    market.unmount();
    renderShell('/');
    expect(screen.getByLabelText('切换主侧栏').closest('.ds-side-bar-header')).not.toBeNull();
  });

  it('无主地址（/404）仍给那句归属说明：那不是空面板，是出路说明', () => {
    renderShell('/404');
    expect(showsWorkspacePanelForPath('/404')).toBe(true);
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();
    expect(screen.getByText(/不属于任何视图/)).toBeInTheDocument();
  });
});

describe('T-207 隐藏面板不等于不可达（f）', () => {
  it('扫榜页上按 Ctrl+Shift+P 能搜到并跳到「模型配置」', async () => {
    renderShell('/market');
    expect(screen.getByTestId('path').textContent).toBe('/market');
    fireEvent.keyDown(window, { key: 'P', ctrlKey: true, shiftKey: true });
    const input = await screen.findByLabelText('搜索页面或功能');
    fireEvent.change(input, { target: { value: '模型配置' } });
    const option = await screen.findByRole('option', { name: /模型配置/ });
    fireEvent.click(option);
    await waitFor(() => expect(screen.getByTestId('path').textContent).toBe('/ai/models'));
  });

  it('标题栏「跳转到页面」按钮在任何页面都在（面板显隐都不影响它）', () => {
    renderShell('/ai/models');
    expect(screen.getByLabelText('跳转到页面')).toBeInTheDocument();
    renderShell('/');
    expect(screen.getAllByLabelText('跳转到页面').length).toBeGreaterThan(0);
  });
});
