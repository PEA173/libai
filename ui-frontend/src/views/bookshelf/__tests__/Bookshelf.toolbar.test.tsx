// @vitest-environment jsdom
/**
 * 层 1-a 回归：书架页自带头部收编进工作区外壳之后，四个集合级动作
 * （导入作品 / 批量管理 / AI 智能检索 / 新建作品）必须**仍然可点且 handler 生效**。
 *
 * ToolbarActions 用 portal 把动作搬到壳顶栏右侧宿主：
 *   - 宿主存在 → 按钮渲染在宿主里（页面内不再有它们）
 *   - 宿主缺失 → 退回原地渲染（ds-toolbar-fallback）
 * 两种路径都不允许把主功能按钮吞掉，也不允许把 handler / 弹窗状态搬走。
 *
 * mock 口径沿用 __tests__/BookSettings.test.tsx（同一套 store / antd message 打法）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import '@testing-library/jest-dom/vitest';

// ---------- 共享 mock 状态（工厂函数内只按引用使用，渲染时才求值，避开 hoist TDZ） ----------
const mockNavigate = vi.fn();
const mockLoadNovels = vi.fn(async () => {});
const mockLoadProjects = vi.fn(async () => {});

const novelState: any = {
  novels: [] as any[],
  currentNovel: null,
  addNovel: vi.fn(),
  deleteNovel: vi.fn(),
  batchDeleteNovels: vi.fn(async () => {}),
  loadChapters: vi.fn(async () => {}),
  setCurrentNovel: vi.fn(),
  loadNovels: mockLoadNovels,
};

const incubationState: any = {
  projects: [] as any[],
  loadProjects: mockLoadProjects,
  /* 2026-09-30 C1：中转页退役后「新建作品」直接创建项目并进工作区 */
  createProject: vi.fn(async () => ({ project_id: 'p_new_1', project_name: '新建孵化项目' })),
  renameProject: vi.fn(async () => {}),
  duplicateProject: vi.fn(async () => null),
  archiveProject: vi.fn(async () => {}),
  deleteProject: vi.fn(async () => {}),
};

const settingsState: any = { theme: 'light', currentModelId: '' };

// zustand 的三种调用都要接住：useStore() / useStore(selector) / useStore.getState()。
// 工厂内只创建函数、不求值 novelState（渲染时才读），避免 mock 工厂早于顶层 const 执行。
vi.mock('../../../stores/useNovelStore', () => {
  const useNovelStore = (selector?: unknown) =>
    typeof selector === 'function' ? (selector as (s: any) => unknown)(novelState) : novelState;
  (useNovelStore as any).getState = () => novelState;
  return { useNovelStore };
});

vi.mock('../../../stores/useIncubationStore', () => {
  const useIncubationStore = (selector?: unknown) =>
    typeof selector === 'function'
      ? (selector as (s: any) => unknown)(incubationState)
      : incubationState;
  (useIncubationStore as any).getState = () => incubationState;
  return { useIncubationStore };
});

vi.mock('../../../stores/useSettingsStore', () => ({
  useSettingsStore: () => settingsState,
}));

vi.mock('../../../hooks/usePageCapability', () => ({
  usePageCapability: () => undefined,
}));

// 挂载即发的两个下载库请求：换成即时成功，避免测试打网络
vi.mock('../../../api/client', async () => {
  const actual: any = await vi.importActual('../../../api/client');
  const ok = async () => ({ data: {} });
  const patched: any = { ...actual };
  for (const key of ['default', 'clientV1', 'aiClient']) {
    const inst = patched[key];
    if (inst && typeof inst === 'object' && typeof inst.get === 'function') {
      inst.get = ok;
      inst.post = ok;
    }
  }
  return patched;
});

// RAG 检索页是 lazy 加载的重型组件，桩化后只验证「按钮 → 抽屉打开」这条链路
vi.mock('../../ai-tools/ragsearch', () => ({
  default: () => <div data-testid="rag-search-stub" />,
}));

vi.mock('../DownloadedNovelDrawer', () => ({
  default: () => null,
}));

vi.mock('antd', async () => {
  const actual: any = await vi.importActual('antd');
  const messageApi = {
    success: vi.fn(),
    error: vi.fn(),
    warning: vi.fn(),
    info: vi.fn(),
    loading: vi.fn(),
    destroy: vi.fn(),
  };
  return {
    ...actual,
    message: {
      ...actual.message,
      ...messageApi,
      useMessage: () => [messageApi, null],
    },
  };
});

vi.mock('react-router-dom', async () => {
  const actual: any = await vi.importActual('react-router-dom');
  return { ...actual, useNavigate: () => mockNavigate };
});

import Bookshelf from '../Bookshelf';
import { publishActionsHost } from '../../../components/layout/WorkbenchToolbar';

/**
 * 只渲染一次：host 为 null 时模拟「不在壳里打开」（宿主缺失 → 原地渲染）。
 * T-411 起宿主不再走 React context（页面在 KeepAlive 里时 fiber 链断在 AliveScope，
 * context 到不了），改成壳 ref 发布 + 页面订阅，这里就用同一个发布口注入。
 */
function renderBookshelf(host: HTMLElement | null) {
  publishActionsHost(host);
  return render(
    <MemoryRouter>
      <Bookshelf />
    </MemoryRouter>
  );
}

function makeHost() {
  const host = document.createElement('div');
  host.className = 'ds-toolbar-host';
  document.body.appendChild(host);
  return host;
}

/* 2026-10-04：「学习引擎」从书架动作区搬走（活动栏第 9 项 + /learning 独立页面），
   宿主按钮数回到 4。注意上一版这个常量叫 FOUR_ACTIONS 却装着 5 个——名字先撒过谎，
   改按钮的人只改数组不改名，数错的时候没人看得出来。 */
/* P0-3：批量管理与番茄作家平台收进「更多」菜单，宿主常驻四钮为导入/AI检索/更多/新建 */
const FOUR_ACTIONS = [/导入作品/, /AI 智能检索/, /更多/, /新建作品/];

describe('Bookshelf 顶部动作 — 收编进壳顶栏后功能不丢', () => {
  beforeEach(() => {
    cleanup();
    // antd 依赖的浏览器 API 在 jsdom 中缺失，需 mock（同 BookSettings.test）
    if (typeof window !== 'undefined' && !window.matchMedia) {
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
    if (typeof (global as any).ResizeObserver === 'undefined') {
      (global as any).ResizeObserver = class ResizeObserver {
        observe() {}
        unobserve() {}
        disconnect() {}
      };
    }
    novelState.currentNovel = null;
    novelState.novels = [];
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
    publishActionsHost(null);
    document.body.querySelectorAll('.ds-toolbar-host').forEach((n) => n.remove());
  });

  it('壳宿主存在时：四个动作 portal 进 .ds-toolbar-host，点击仍由页面自己的 handler 处理', async () => {
    const host = makeHost();
    renderBookshelf(host);

    await waitFor(() => {
      for (const name of FOUR_ACTIONS) {
        expect(within(host).getByRole('button', { name })).toBeInTheDocument();
      }
    });
    // 宿主里恰好只有这四个动作，没有把别的页面按钮误搬进来
    expect(within(host).getAllByRole('button')).toHaveLength(4);

    // 「更多」菜单里批量管理与番茄作家平台仍可达
    fireEvent.click(within(host).getByRole('button', { name: /更多/ }));
    expect(await screen.findByRole('menuitem', { name: /批量管理/ })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /番茄作家平台/ })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });

    fireEvent.click(within(host).getByRole('button', { name: /新建作品/ }));
    // C1 后「新建作品」就地创建孵化项目并直达工作区，不再经过 /incubate 中转页
    await waitFor(() => {
      expect(incubationState.createProject).toHaveBeenCalled();
      expect(mockNavigate).toHaveBeenCalledWith('/incubate/p_new_1/workspace');
    });
  });

  it('宿主缺失时：退回原地渲染，「更多 → 批量管理」仍进入批量模式', async () => {
    // 0 部作品时批量管理禁用（无事可管）；有作品时仍可进入批量模式
    novelState.novels = [{
      id: 'n1', title: '测试书', genre: '男频-传统玄幻', status: 'draft',
      wordCount: 100, chapterCount: 1, updatedAt: new Date().toISOString(),
    }];
    renderBookshelf(null);

    const importBtn = await screen.findByRole('button', { name: /导入作品/ });
    expect(importBtn).toBeInTheDocument();
    for (const name of FOUR_ACTIONS) {
      expect(screen.getByRole('button', { name })).toBeInTheDocument();
    }

    fireEvent.click(screen.getByRole('button', { name: /更多/ }));
    fireEvent.click(await screen.findByRole('menuitem', { name: /批量管理/ }));
    await waitFor(() => expect(screen.getByRole('button', { name: /退出批量/ })).toBeInTheDocument());
    expect(screen.queryByRole('button', { name: /新建作品/ })).toBeNull();
  });

  it('「导入作品」开页面自有弹窗、「AI 智能检索」开检索抽屉：portal 改动没切断弹窗状态', async () => {
    renderBookshelf(null);

    fireEvent.click(await screen.findByRole('button', { name: /导入作品/ }));
    await waitFor(() =>
      expect(screen.getByText('支持 TXT、MD、DOCX 格式，可同时拖入多个文件批量导入')).toBeInTheDocument()
    );

    fireEvent.click(screen.getByRole('button', { name: /AI 智能检索/ }));
    await waitFor(() => expect(screen.getByTestId('rag-search-stub')).toBeInTheDocument());
    expect(screen.getByText('跨书 AI 智能检索')).toBeInTheDocument();
  });

  it('页面不再渲染自己的大标题与副标题（壳顶栏面包屑已提供，同页不留两个标题）', async () => {
    renderBookshelf(null);
    await screen.findByRole('button', { name: /导入作品/ });

    expect(screen.queryByText('管理你的所有作品')).toBeNull();
    expect(screen.queryByRole('heading', { name: /书架主页/ })).toBeNull();
    // 「书架主页」只剩 tab 切换条那一处（本轮不动 tab 条）
    expect(screen.getAllByText('书架主页')).toHaveLength(1);
  });
});
