// @vitest-environment jsdom
/**
 * T-343：思考强度并进模型选择（一个控件、默认「自动」、可持久化、只给可用档位）。
 *
 * 断言的是**用户能看见的结构**，不是实现细节：
 *   a. 顶部只剩一个控件：模型选择器内含强度入口，原独立控件不存在；
 *   b. 当前值合成显示（模型 · 自动）；
 *   c. 未选择过（含清空 localStorage 后首启）默认「自动」；
 *   d. 选择持久化：选了高挡，刷新后读回高挡；
 *   e. 不支持的档位不渲染（参数化：支持集 == 实际渲染集）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}
if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
}

// /ai/models 下发「未声明档位」的模型（reasoning_efforts = []）
// aiClient 也要给桩：T-358 的探针走 aiClient（300s 实例）。缺它时每次挂载都抛
// "No aiClient export"，判定状态变成"谁先失败谁说了算"，本文件就断言不出确定的档位表。
vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn().mockResolvedValue({
      data: {
        configuredModels: [
          { id: 'm-nv', config_id: 'm-nv', model_id: 'm-nv', provider: 'nvidia', reasoning_efforts: [] },
        ],
      },
    }),
  },
  aiClient: {
    get: vi.fn().mockResolvedValue({ data: { verdict: 'unknown', reason: 'not_probed', probed_at: null } }),
    post: vi.fn().mockResolvedValue({ data: { verdict: 'unknown', reason: 'not_probed', probed_at: null } }),
  },
  unwrapData: (resp: any) => resp?.data ?? resp,
}));

import { AIModelControl } from '../AIModelControl';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { AUTO_EFFORT, EFFORT_LEVELS, resetEffortProbeStates } from '@/lib/effortSupport';

const model = (over: Record<string, unknown> = {}) => ({
  id: 'm-nv',
  name: 'nvidia/nemotron-3.5-lightning-30b-a3b',
  provider: 'nvidia',
  model: 'nvidia/nemotron-3.5-lightning-30b-a3b',
  maxTokens: 8192,
  temperature: 0.7,
  capabilities: ['chat'],
  apiKey: 'sk-test',
  ...over,
});

const storage = () => useSettingsStore as unknown as { persist: { rehydrate: () => Promise<void>; clearStorage: () => void; getOptions: () => { name: string } } };

function setModel(over: Record<string, unknown> = {}, effort = '') {
  const m = model(over);
  useSettingsStore.setState({
    models: [m] as never,
    currentModelId: m.id as string,
    reasoningEffort: effort,
    modelConnectionStatus: {},
    modelConnectionErrors: {},
    modelLatency: {},
    manuallyDisconnected: {},
  });
  return m;
}

function openPanel() {
  fireEvent.click(screen.getByTestId('model-select-trigger'));
}

function renderedLevels(): string[] {
  const section = screen.getByTestId('model-effort-section');
  return Array.from(section.querySelectorAll('[data-testid="effort-chip"]'))
    .map((el) => el.getAttribute('data-effort') || '')
    .filter((v) => (EFFORT_LEVELS as string[]).includes(v));
}

function chip(value: string): HTMLElement {
  const section = screen.getByTestId('model-effort-section');
  const found = Array.from(section.querySelectorAll('[data-testid="effort-chip"]'))
    .find((el) => el.getAttribute('data-effort') === value) as HTMLElement | undefined;
  if (!found) throw new Error(`没有找到档位胶囊: ${value}`);
  return found;
}

beforeEach(() => {
  // 探针状态是模块级共享缓存：每条用例从"未检测"起步，才谈得上确定
  resetEffortProbeStates();
  setModel();
});

describe('T-343 a) 合并后顶部只剩一个控件', () => {
  it('模型选择器内含强度入口，原独立强度控件不存在', async () => {
    render(<AIModelControl />);
    const root = await screen.findByTestId('ai-model-control');
    // 唯一触发器 = 模型选择器
    expect(root.querySelectorAll('[data-testid="model-select-trigger"]').length).toBe(1);
    // 原来的两个独立强度控件都不在了
    expect(screen.queryByTestId('reasoning-effort-button')).toBeNull();
    expect(screen.queryByTestId('reasoning-effort-generic')).toBeNull();
    // 强度入口在模型下拉里面：不点开就没有，点开模型下拉才出现
    expect(screen.queryByTestId('model-effort-section')).toBeNull();
    openPanel();
    const section = await screen.findByTestId('model-effort-section');
    expect(section).toBeInTheDocument();
    // 同一块面板里既有模型行，也有强度段（一段模型、一段强度）
    const panel = section.parentElement as HTMLElement;
    expect(panel.querySelectorAll('[data-testid="model-select-row"]').length).toBeGreaterThan(0);
    expect(document.querySelectorAll('[data-testid="model-effort-section"]').length).toBe(1);
  });
});

describe('T-343 b) 当前值合成显示', () => {
  it('模型 · 自动（默认），选了高挡后变成 模型 · 高', async () => {
    // T-358 §6：未检测时按**模型声明**渲染档位。要断言"能选高强度"，
    // 这个模型就必须声明低/中/高；未声明的模型在未检测时只有一档「想」（见 e 段）。
    setModel({ reasoningEfforts: ['low', 'medium', 'high'] });
    render(<AIModelControl />);
    const trigger = await screen.findByTestId('model-select-trigger');
    await waitFor(() => expect(screen.getByTestId('effort-current-label').textContent).toContain('自动'));
    expect(screen.getByTestId('effort-current-label').getAttribute('data-effort')).toBe(AUTO_EFFORT);
    expect(trigger.textContent).toContain('· 自动');

    openPanel();
    await screen.findByTestId('model-effort-section');
    fireEvent.click(chip('high'));

    await waitFor(() => expect(screen.getByTestId('effort-current-label').getAttribute('data-effort')).toBe('high'));
    expect(screen.getByTestId('effort-current-label').textContent).toContain('高');
    expect(screen.getByTestId('model-select-trigger').textContent).toContain('· 高');
  });
});

describe('T-343 c) 默认 = 自动（清空 localStorage 后首启）', () => {
  it('没有持久化选择时，渲染后落到「自动」', async () => {
    storage().persist.clearStorage();
    setModel({}, '');
    render(<AIModelControl />);
    await waitFor(() => expect(useSettingsStore.getState().reasoningEffort).toBe(AUTO_EFFORT));
    expect(await screen.findByTestId('effort-current-label')).toHaveTextContent('自动');
  });

  it('已经选过别的档位时不会被默认值覆盖', async () => {
    storage().persist.clearStorage();
    setModel({ reasoningEfforts: ['low', 'medium', 'high'] }, 'medium');
    render(<AIModelControl />);
    await waitFor(() => expect(screen.getByTestId('effort-current-label').getAttribute('data-effort')).toBe('medium'));
    expect(useSettingsStore.getState().reasoningEffort).toBe('medium');
  });
});

describe('T-343 d) 选择持久化（刷新读回）', () => {
  it('选高挡后写进 localStorage；模拟刷新（内存清空 + 还原存储 + rehydrate）读回高挡', async () => {
    setModel({ reasoningEfforts: ['low', 'medium', 'high'] }, 'auto');
    const { unmount } = render(<AIModelControl />);
    openPanel();
    await screen.findByTestId('model-effort-section');
    fireEvent.click(chip('high'));
    await waitFor(() => expect(useSettingsStore.getState().reasoningEffort).toBe('high'));

    const name = storage().persist.getOptions().name;
    const raw = window.localStorage.getItem(name) || '';
    expect(raw).toContain('"reasoningEffort":"high"');

    // 刷新 = 组件卸载 + 内存清空 + 存储仍是刷新前那一份，然后由持久化层读回
    unmount();
    window.localStorage.clear();
    useSettingsStore.setState({ reasoningEffort: '' });
    window.localStorage.setItem(name, raw);
    await storage().persist.rehydrate();
    expect(useSettingsStore.getState().reasoningEffort).toBe('high');

    // 新挂载的控件显示的也是高挡（用户刷新后看到的就是这个）
    // 真实首启时 models 由 GET /api/ai/models 重新拉回，这里直接补回模型清单
    useSettingsStore.setState({
      models: [model({ reasoningEfforts: ['low', 'medium', 'high'] })] as never,
      currentModelId: 'm-nv',
    });
    render(<AIModelControl />);
    await waitFor(() => expect(screen.getByTestId('effort-current-label').getAttribute('data-effort')).toBe('high'));
    expect(screen.getByTestId('model-select-trigger').textContent).toContain('· 高');
  });
});

describe('T-343 e) 不支持的档位不渲染（参数化：支持集 == 实际渲染集）', () => {
  // 新契约（T-358「按模型分流」，用户拍板的方案 C，取代 T-018c/Q-16 的"未声明就给通用三档"）：
  //   未检测 + 有声明 ⇒ 照声明渲染；
  //   未检测 + 无声明 ⇒ 只给一档「想」（用 low 承载），并给「检测该模型」入口；
  //   通用三档只在探针结论为 multi 时出现（本文件的桩固定判 unknown，见 t358.effortLadder.test.ts）。
  const cases: Array<{ name: string; reasoningEfforts?: string[]; expected: string[] }> = [
    { name: '只声明 high', reasoningEfforts: ['high'], expected: ['high'] },
    { name: '声明 low/medium/high', reasoningEfforts: ['low', 'medium', 'high'], expected: ['low', 'medium', 'high'] },
    { name: '四个全声明', reasoningEfforts: ['low', 'medium', 'high', 'max'], expected: ['low', 'medium', 'high', 'max'] },
    { name: '声明 medium/high（无 low 无 max）', reasoningEfforts: ['medium', 'high'], expected: ['medium', 'high'] },
    { name: '未声明档位且未检测 → 只给一档「想」（不再摆没测到的低/中/高）', reasoningEfforts: undefined, expected: ['low'] },
  ];

  for (const c of cases) {
    it(c.name, async () => {
      setModel(c.reasoningEfforts ? { reasoningEfforts: c.reasoningEfforts } : {});
      render(<AIModelControl />);
      openPanel();
      await screen.findByTestId('model-effort-section');
      expect(renderedLevels()).toEqual(c.expected);
      // 「自动」永远有（默认值），但不会作为 effort 发出 —— 见 lib/effortSupport.mapTierToEffort
      expect(chip(AUTO_EFFORT)).toBeInTheDocument();
    });
  }

  it('「关闭」在任何模型上都给（关闭 ≠ 空）：未声明模型是 自动 · 想 · 关闭 三颗', async () => {
    setModel({ reasoningEfforts: ['low', 'high'] });
    const first = render(<AIModelControl />);
    openPanel();
    await screen.findByTestId('model-effort-section');
    expect(chip('off')).toBeInTheDocument();
    first.unmount();

    setModel();
    render(<AIModelControl />);
    openPanel();
    await screen.findByTestId('model-effort-section');
    // 新契约（T-358 §6「三种结论 → 三种档位集合」）：unknown + 无声明 = 自动 · 想 · 关闭。
    // T-018c 时代「未声明时空/off 等价，所以不给关闭」的前提已不成立 ——
    // 档位表恒有至少一档「想」，关闭是"连想都不想"，是另一个可选项。
    const section = screen.getByTestId('model-effort-section');
    expect(Array.from(section.querySelectorAll('[data-testid="effort-chip"]'))
      .map((el) => el.getAttribute('data-effort'))).toEqual(['auto', 'low', 'off']);
  });

  it('换了模型后旧档位不在新模型档位集里 → 收敛回自动（不留一个不可用的档位在身上）', async () => {
    setModel({ reasoningEfforts: ['low', 'medium', 'high', 'max'] }, 'max');
    const { unmount } = render(<AIModelControl />);
    await waitFor(() => expect(screen.getByTestId('effort-current-label').getAttribute('data-effort')).toBe('max'));
    unmount();

    setModel({ reasoningEfforts: ['low', 'high'] }, 'max');
    render(<AIModelControl />);
    await waitFor(() => expect(useSettingsStore.getState().reasoningEffort).toBe(AUTO_EFFORT));
  });
});
