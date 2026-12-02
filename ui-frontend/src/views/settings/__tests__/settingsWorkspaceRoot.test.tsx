/**
 * @vitest-environment jsdom
 *
 * T-362：设置页两件事的回归网
 *   ① 「工作区目录」回到「通用」标签（用户找不到它），且与「智能体安全与权限」里那处
 *      是**同一个组件 / 同一份数据源**——改一处两处同时变；
 *   ② 「快捷入口」那排「跳转到别的页面」的按钮整块删掉（左侧栏与标签页本来就有入口）。
 *
 * 本文件只渲染设置页与它的共享工作区组件；页面里的重型子分区一律打桩，
 * 免得把别的域的组件拖进这条用例里。
 *
 * T-367：这一节曾经叠了两个框（只读长条 + 草稿输入，路径一模一样），用户以为坏了。
 * 现在路径只有**一个**输入框（既是显示也是编辑），下面的 `T-367` 用例把它钉死。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { App as AntApp } from 'antd';
import { MemoryRouter } from 'react-router-dom';

const mockPost = vi.fn(async (url: string, payload: any) => {
  if (String(url) === '/settings/agent-policy') {
    // 桩后端：记住刚写进去的值，后续 GET 读回来（用于「两处同时变」的交叉验证）
    policyState = { ...policyState, ...payload };
  }
  return { data: { code: 0, success: true, data: {} } };
});

let policyState: Record<string, any> = {};

function buildPolicy(overrides: Record<string, any> = {}) {
  return {
    data: {
      code: 0,
      success: true,
      data: {
        mutation_gate_mode: 'always_ask',
        plan_approval_enforced: true,
        audit_logging_enabled: true,
        allow_terminal: false,
        autonomous_whitelist: [],
        capabilities: {},
        access_mode: 'workspace_write',
        workspace_root: 'G:/ws-root',
        workspace_novel_id: '',
        workspace_root_default: 'G:/软件根',
        label: '全局 AI',
        description: '',
        ceiling: { capabilities: [], tools: [] },
        locked_capabilities: [],
        presets: {},
        preset_labels: {},
        effective_note: '保存后将在下次会话生效',
        ...overrides,
      },
    },
  };
}

vi.mock('../../../api/client', () => ({
  default: {
    get: vi.fn(async (url: string) => {
      const path = String(url);
      if (path.includes('agent-policy/audit')) return { data: { data: { entries: [] } } };
      if (path.includes('audit-stats')) return { data: { data: { total: 0 } } };
      if (path.includes('tool-registry-matrix')) return { data: { data: { tools: [] } } };
      if (path.includes('agent-policy')) return { data: { data: { ...policyState } } };
      return { data: { data: {} } };
    }),
    post: (...args: any[]) => mockPost(...(args as [string, any])),
  },
}));

vi.mock('../../../hooks/usePageCapability', () => ({
  usePageCapability: () => undefined,
}));

vi.mock('../../../stores/useSettingsStore', () => {
  const state: Record<string, any> = {
    theme: 'light',
    autoAnalyzeUpTo: 50,
    autoAnalyzeCloud: false,
    models: [],
    currentModelId: null,
    toggleTheme: () => undefined,
    setAutoAnalyzeUpTo: () => undefined,
    setAutoAnalyzeCloud: () => undefined,
  };
  const hook: any = () => ({
    theme: state.theme,
    autoAnalyzeUpTo: state.autoAnalyzeUpTo,
    autoAnalyzeCloud: state.autoAnalyzeCloud,
  });
  hook.getState = () => state;
  hook.setState = () => undefined;
  return { useSettingsStore: hook };
});

/* 设置页里的其它分区：与 T-362 无关，打成空桩 */
vi.mock('@/components/ai/WebSearchSettings', () => ({ WebSearchSettings: () => null }));
vi.mock('@/components/downloader/CookiePanel', () => ({ default: () => null }));
vi.mock('../TokenSavingsRadar', () => ({ TokenSavingsRadar: () => null }));
vi.mock('../DownloadSettings', () => ({ DownloadSettings: () => null }));
vi.mock('../BeautyFontSection', () => ({ BeautyFontSection: () => null }));
vi.mock('../HealthDiagnostic', () => ({ default: () => null }));
vi.mock('../ObsidianSettings', () => ({ default: () => null }));
vi.mock('../MCPSettingsSection', () => ({ MCPSettingsSection: () => null }));
vi.mock('../AssistantModeSettings', () => ({ AssistantModeSettings: () => null }));
vi.mock('../MobileSyncSection', () => ({ MobileSyncSection: () => null }));
vi.mock('../BrowserDataSection', () => ({ BrowserDataSection: () => null }));
vi.mock('../../plugins/Plugins', () => ({ PluginsSettingsSection: () => null }));

// antd 的 Tabs / Card 依赖 ResizeObserver；jsdom 没有，打个空桩（与仓库其它用例同一手法）
const ROStub = class {
  observe() {}
  unobserve() {}
  disconnect() {}
};
(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = ROStub;

import Settings from '../Settings';

const SETTINGS_SRC = readFileSync(resolve(__dirname, '../Settings.tsx'), 'utf-8');
const SECURITY_SRC = readFileSync(resolve(__dirname, '../AgentSecuritySettings.tsx'), 'utf-8');
const NAV_SRC = readFileSync(resolve(__dirname, '../../../navigation/navigationRegistry.tsx'), 'utf-8');

/** 路径输入框（T-367 之后每个工作区小节里有且只有这一个 input） */
function rootInput(sectionIndex?: number): HTMLInputElement {
  const inputs = screen.getAllByTestId('workspace-root-input');
  const node = inputs[sectionIndex ?? 0];
  return node as HTMLInputElement;
}

function workspaceSections(): HTMLElement[] {
  return screen.getAllByTestId('workspace-root-section');
}

/** 这一节里 data-testid 为 workspace-root-input 的 input 数量（用来断言「只有一个框」） */
function editableInputCount(section: HTMLElement): number {
  return section.querySelectorAll('input[data-testid="workspace-root-input"]').length;
}

/* T-368：设置页改成「左栏导航 + 主区只挂当前分区」，不再像 antd Tabs 那样
   把访问过的面板都留在树上。所以「两处同源」这类用例改成**分别渲染两页**来验证：
   一处保存后，另一处重新挂载时必须读到同一个值（那才是同源，不是同屏）。 */
function renderSettings(tab?: string) {
  return render(
    <AntApp>
      <MemoryRouter initialEntries={[tab ? `/settings?tab=${tab}` : '/settings']}>
        <Settings />
      </MemoryRouter>
    </AntApp>,
  );
}

beforeEach(() => {
  mockPost.mockClear();
  policyState = buildPolicy().data.data;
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
});

describe('T-362 ①「通用」里的工作区目录', () => {
  it('a. 「通用」标签里有「工作区」一节，显示后端给的真实路径', async () => {
    renderSettings();
    await waitFor(() => expect(rootInput().value).toBe('G:/ws-root'));
    expect(screen.getByText('工作区')).toBeTruthy();
    expect(screen.getByText(/AI 只能在这个目录里修改文件；读取不受限/)).toBeTruthy();
    expect(screen.getByTestId('workspace-root-change')).toBeTruthy();
    expect(screen.getByTestId('workspace-root-default')).toBeTruthy();
    expect(screen.getByTestId('workspace-root-copy')).toBeTruthy();
  });

  it('b. 与「智能体安全与权限」里那处同源：一处保存，另一处读到同一个值', async () => {
    // ① 在「智能体安全与权限」那一处点「恢复默认」
    const security = renderSettings('agent_security');
    await waitFor(() => expect(workspaceSections().length).toBe(1));
    expect(editableInputCount(workspaceSections()[0])).toBe(1);
    await waitFor(() => expect(rootInput().value).toBe('G:/ws-root'));
    fireEvent.click(screen.getByTestId('workspace-root-default'));
    await waitFor(() => expect(rootInput().value).toBe('G:/软件根'));
    security.unmount();

    // ② 重新挂载「通用」：它读到的是同一份策略（同一个端点、同一个默认值来源）
    renderSettings();
    await waitFor(() => expect(rootInput().value).toBe('G:/软件根'));
    expect(editableInputCount(workspaceSections()[0])).toBe(1);
    // 两处都只有一份实现：路径控件的 data-testid 只由共享组件产出
    expect(SETTINGS_SRC).toContain('<WorkspaceRootSection');
    expect(SECURITY_SRC).toContain('<WorkspaceRootSection');
    expect(SECURITY_SRC).not.toContain('data-testid="workspace-root-input"');
    expect(SETTINGS_SRC).not.toContain('data-testid="workspace-root-input"');
  });

  it('c1. 「通用」里改路径走同一个端点，且回传整份策略（不只发工作区字段）', async () => {
    renderSettings();
    await waitFor(() => expect(rootInput().value).toBe('G:/ws-root'));
    fireEvent.click(screen.getByTestId('workspace-root-change'));
    fireEvent.change(rootInput(), {
      target: { value: 'G:/新工作区' },
    });
    fireEvent.click(screen.getByTestId('workspace-root-save'));
    await waitFor(() => expect(mockPost).toHaveBeenCalled());
    const [url, payload] = (mockPost.mock.calls as unknown as Array<[string, any]>).find(
      ([u]) => u === '/settings/agent-policy',
    ) as [string, any];
    expect(url).toBe('/settings/agent-policy');
    expect(payload.workspace_root).toBe('G:/新工作区');
    expect(payload.tier).toBe('global');
    // 只发工作区一个字段会把别的开关打回默认值，所以必须整份回传
    expect(payload.mutation_gate_mode).toBe('always_ask');
    expect(payload.audit_logging_enabled).toBe(true);
    expect(payload.access_mode).toBe('workspace_write');
  });

  it('c2. 「通用」里「恢复默认」用的是后端给的默认值，前端不写死路径', async () => {
    renderSettings();
    await waitFor(() => expect(rootInput().value).toBe('G:/ws-root'));
    fireEvent.click(screen.getByTestId('workspace-root-default'));
    await waitFor(() => {
      const hit = (mockPost.mock.calls as unknown as Array<[string, any]>).some(
        ([url, payload]) => url === '/settings/agent-policy' && payload?.workspace_root === 'G:/软件根',
      );
      expect(hit).toBe(true);
    });
  });
});

describe('T-362 ②「快捷入口」整块删除', () => {
  it('d. 整块不再渲染（无标题、无那排按钮文案）', async () => {
    renderSettings();
    await waitFor(() => expect(rootInput().value).toBe('G:/ws-root'));
    expect(screen.queryByText('快捷入口')).toBeNull();
    expect(screen.queryByText(/模型配置（API 密钥/)).toBeNull();
    expect(screen.queryByText(/历史对话（搜索/)).toBeNull();
    expect(screen.queryByText(/插件（安装/)).toBeNull();
    expect(screen.queryByText(/当前默认模型/)).toBeNull();
  });

  it('e. 设置页里不再有离开设置页的跳转（源码断言）', () => {
    expect(SETTINGS_SRC).not.toMatch(/navigate\(\s*['"`]\/ai\/models/);
    expect(SETTINGS_SRC).not.toMatch(/navigate\(\s*['"`]\/history/);
    expect(SETTINGS_SRC).not.toMatch(/navigate\(\s*['"`]\/plugins/);
    expect(SETTINGS_SRC).not.toContain('useNavigate');
  });

  it('f. 被删的 9 个入口在左侧栏或本页标签里本来就有落点', () => {
    // 侧栏本来就有：模型配置 / 历史对话 / 插件 / 手机访问
    for (const path of ['/ai/models', '/history', '/plugins', '/settings/mobile']) {
      expect(NAV_SRC).toContain(`path: '${path}'`);
    }
    // 其余都在本页标签条上（点一下就在当前页，不用被带走）
    for (const key of ['assistant_mode', 'agent_security', 'mcp', 'plugins', 'health', 'obsidian']) {
      expect(SETTINGS_SRC).toContain(`key: '${key}'`);
    }
  });

  it('g. 删块后「通用」卡片结构完整：主题 → 工作区 → 分析策略，不留空洞', async () => {
    renderSettings();
    await waitFor(() => expect(rootInput().value).toBe('G:/ws-root'));
    const text = document.body.textContent || '';
    console.log('BODY_TEXT_PREFIX>>>', text.slice(0, 400));
    const iTheme = text.indexOf('界面主题');
    const iWorkspace = text.indexOf('AI 只能在这个目录里修改文件；读取不受限');
    // 锚点用「分析策略」那一节里的唯一行：卡片标题 `⚙️ 通用与分析策略` 也会命中「分析策略」，
    // 用它当坐标会把标签栏算成正文（T-367 修正锚点，顺序意图不变）。
    const iStrategy = text.indexOf('自动分析阈值（章节数）');
    expect(iTheme).toBeGreaterThanOrEqual(0);
    expect(iWorkspace).toBeGreaterThan(iTheme);
    expect(iStrategy).toBeGreaterThan(iWorkspace);
    // 删掉的块没留下空标题 / 空容器
    expect(text).not.toContain('快捷入口');
    expect(document.querySelectorAll('.ant-card-head-title').length).toBeGreaterThan(0);
  });
});

describe('T-367 工作区收敛成一个路径控件（不再叠两条一样的路径）', () => {
  const COMPONENT_SRC = readFileSync(
    resolve(__dirname, '../../../components/settings/WorkspaceRootSection.tsx'),
    'utf-8',
  );

  it('a. 「通用」里只有 1 个可编辑路径框，旧的草稿框与只读长条块都不在了', async () => {
    renderSettings();
    await waitFor(() => expect(rootInput().value).toBe('G:/ws-root'));
    const section = workspaceSections()[0];
    // 这一节里的 input 总数就是 1：没有第二个框可数
    expect(section.querySelectorAll('input').length).toBe(1);
    expect(editableInputCount(section)).toBe(1);
    // 旧的两个 testid 与它不共存
    expect(document.querySelectorAll('[data-testid="workspace-root-draft"]').length).toBe(0);
    expect(document.querySelectorAll('[data-testid="workspace-root-current"]').length).toBe(0);
    expect(screen.queryByTestId('workspace-root-current')).toBeNull();
    expect(screen.queryByTestId('workspace-root-draft')).toBeNull();
  });

  it('b. 框里显示的是后端给的当前路径（不是默认目录、不是占位文案）', async () => {
    renderSettings();
    await waitFor(() => expect(rootInput().value).toBe('G:/ws-root'));
    expect(rootInput().value).toBe('G:/ws-root');
    // 当前值来自后端 workspace_root，而不是 workspace_root_default
    expect(rootInput().value).not.toBe('G:/软件根');
    expect(rootInput().placeholder).toBe('AI 只能在这个目录里修改文件');
    expect(screen.getByText(/AI 只能在这个目录里修改文件；读取不受限/)).toBeTruthy();
  });

  it('c. 未编辑时「保存」禁用且点了不发请求；编辑后可用并只提交改动后的路径', async () => {
    renderSettings();
    await waitFor(() => expect(rootInput().value).toBe('G:/ws-root'));
    const saveButton = () => screen.getByTestId('workspace-root-save') as HTMLButtonElement;
    expect(saveButton().disabled).toBe(true);
    fireEvent.click(saveButton());
    expect(
      (mockPost.mock.calls as unknown as Array<[string, any]>).some(([u]) => u === '/settings/agent-policy'),
    ).toBe(false);

    fireEvent.change(rootInput(), { target: { value: 'G:/改过的目录' } });
    await waitFor(() => expect(saveButton().disabled).toBe(false));
    fireEvent.click(saveButton());
    await waitFor(() => expect(mockPost).toHaveBeenCalled());
    const [, payload] = (mockPost.mock.calls as unknown as Array<[string, any]>).find(
      ([u]) => u === '/settings/agent-policy',
    ) as [string, any];
    expect(payload.workspace_root).toBe('G:/改过的目录');
    // 存完就回到「未改动」状态：框仍只有一个，值就是新路径
    await waitFor(() => expect(rootInput().value).toBe('G:/改过的目录'));
    expect(saveButton().disabled).toBe(true);
  });

  it('d. 「更改…」调目录选择器，并把选中的目录回填进同一个输入框', async () => {
    const picker = vi.fn(async () => ({ path: 'G:/用户选的目录' }));
    (window as unknown as { showDirectoryPicker?: unknown }).showDirectoryPicker = picker;
    try {
      renderSettings();
      await waitFor(() => expect(rootInput().value).toBe('G:/ws-root'));
      fireEvent.click(screen.getByTestId('workspace-root-change'));
      await waitFor(() => expect(rootInput().value).toBe('G:/用户选的目录'));
      expect(picker).toHaveBeenCalledTimes(1);
      // 回填后「保存」立刻可用，一次请求就能落库
      fireEvent.click(screen.getByTestId('workspace-root-save'));
      await waitFor(() => {
        const hit = (mockPost.mock.calls as unknown as Array<[string, any]>).some(
          ([u, body]) => u === '/settings/agent-policy' && body?.workspace_root === 'G:/用户选的目录',
        );
        expect(hit).toBe(true);
      });
    } finally {
      delete (window as unknown as { showDirectoryPicker?: unknown }).showDirectoryPicker;
    }
  });

  it('e. 「恢复默认」回到软件根，唯一的那个框跟着变成默认值', async () => {
    renderSettings();
    await waitFor(() => expect(rootInput().value).toBe('G:/ws-root'));
    fireEvent.click(screen.getByTestId('workspace-root-default'));
    await waitFor(() => expect(rootInput().value).toBe('G:/软件根'));
    expect(workspaceSections()[0].querySelectorAll('input').length).toBe(1);
  });

  it('f. 「智能体安全与权限」里的同一节也是 1 个输入框（同组件，不叠框）', async () => {
    renderSettings('agent_security');
    await waitFor(() => expect(workspaceSections().length).toBe(1));
    for (const section of workspaceSections()) {
      expect(editableInputCount(section)).toBe(1);
      expect((section.querySelector('input[data-testid="workspace-root-input"]') as HTMLInputElement).value)
        .toBe('G:/ws-root');
    }
    // 权限那一处多带「作品范围」（showNovel），它同样是单个输入框 + 保存
    const novelHosts = workspaceSections().filter(
      (s) => s.querySelector('[data-testid="workspace-novel-input"]') !== null,
    );
    expect(novelHosts.length).toBe(1);
    expect(novelHosts[0].querySelectorAll('input[data-testid="workspace-novel-input"]').length).toBe(1);
    // 整棵树里没有第二个只读展示块
    expect(document.querySelectorAll('[data-testid="workspace-root-current"]').length).toBe(0);
  });

  it('g. 源码只产出这一个路径输入框，第二个框的痕迹已清干净', () => {
    expect(COMPONENT_SRC).not.toContain('workspace-root-current');
    expect(COMPONENT_SRC).not.toContain('workspace-root-draft');
    expect((COMPONENT_SRC.match(/data-testid="workspace-root-input"/g) || []).length).toBe(1);
    // 这一节不再自带一个「只读样式的长条 div」：路径只由 input 承载
    expect(COMPONENT_SRC).not.toMatch(/fontFamily: 'monospace'[\s\S]{0,200}\{\s*unavailable/);
  });
});
