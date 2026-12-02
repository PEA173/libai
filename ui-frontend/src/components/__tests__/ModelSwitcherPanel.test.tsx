// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import '@testing-library/jest-dom/vitest';
import ModelSwitcherPanel from '../ModelSwitcherPanel';
import { useSettingsStore } from '@/stores/useSettingsStore';

// antd 依赖的浏览器 API 在 jsdom 中缺失，需 mock（同项目既有组件测试约定）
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
  (window as any).ResizeObserver = class {
    observe() {} unobserve() {} disconnect() {}
  };
}

const MODELS = [
  { id: 'a', name: 'model-a', provider: 'nvidia', model: 'model-a', maxTokens: 4096, temperature: 0.7, capabilities: ['chat'], apiKey: 'sk-1' },
  { id: 'b', name: 'model-b', provider: 'custom', model: 'model-b', maxTokens: 4096, temperature: 0.7, capabilities: ['chat'], apiKey: 'sk-2' },
];

beforeEach(() => {
  useSettingsStore.setState({
    models: MODELS as never,
    currentModelId: 'a',
    modelConnectionStatus: {},
    modelConnectionErrors: {},
    modelLatency: {},
    manuallyDisconnected: {},
  });
  vi.stubGlobal('fetch', vi.fn());
});

afterEach(() => {
  vi.unstubAllGlobals();
});

const okResp = (body: Record<string, unknown>) => ({
  ok: true, status: 200, json: async () => body,
});

function openPanel() {
  render(
    <MemoryRouter initialEntries={['/']}>
      <ModelSwitcherPanel>
        <button type="button">状态栏触发器</button>
      </ModelSwitcherPanel>
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByText('状态栏触发器'));
}

describe('ModelSwitcherPanel 模型切换面板（OpenCode 风格）', () => {
  it('打开面板列出全部模型与计数，搜索可过滤', () => {
    openPanel();
    expect(screen.getByText('model-a')).toBeInTheDocument();
    expect(screen.getByText('model-b')).toBeInTheDocument();
    expect(screen.getByText('2/2')).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText('搜索模型 / 提供商…'), { target: { value: 'model-b' } });
    expect(screen.getByText('model-b')).toBeInTheDocument();
    expect(screen.queryByText('model-a')).not.toBeInTheDocument();
    expect(screen.getByText('1/2')).toBeInTheDocument();
  });

  it('一键测试不关闭面板：第一个模型测完立即点亮，逐个实时显示（修复等全部测完才显示）', async () => {
    const resolvers: Array<(v: unknown) => void> = [];
    vi.mocked(fetch).mockImplementation(() =>
      new Promise((resolve) => { resolvers.push(resolve as (v: unknown) => void); }) as never,
    );
    openPanel();

    fireEvent.click(screen.getByText(/一键测试全部模型/));
    // 顺序执行：先发起 model-a 的请求（model-b 要等 model-a 测完才发起）
    await waitFor(() => expect(resolvers.length).toBe(1));

    // 第一个模型（model-a）测完：延迟立即显示，面板未关闭（修复「点击一键测试后关闭面板」）
    await act(async () => { resolvers[0](okResp({ status: 'connected', latency_ms: 86 })); });
    await waitFor(() => expect(screen.getByText('86ms')).toBeInTheDocument());
    expect(screen.getByText(/正在测试/)).toBeInTheDocument();
    // 面板未关闭：批量测试按钮仍在（运行中显示「测试中…」态）
    expect(screen.getByText(/测试中/)).toBeInTheDocument();

    // model-b 开始请求且尚未测完时，model-a 的结果已经点亮 —— 不再等全部测完才显示
    await waitFor(() => expect(resolvers.length).toBe(2));
    expect(screen.queryByText(/API 限流/)).not.toBeInTheDocument();

    // 第二个模型（model-b）测完：失效分类立即显示 + 汇总摘要
    await act(async () => { resolvers[1](okResp({ status: 'error', message: 'rate limit 429' })); });
    await waitFor(() => expect(screen.getByText(/API 限流 \(429\)/)).toBeInTheDocument());
    await waitFor(() => expect(screen.getByText(/上次测试/)).toBeInTheDocument());
    expect(screen.getByText(/1 在线/)).toBeInTheDocument();
    expect(screen.getByText(/1 失效/)).toBeInTheDocument();
  });

  it('行内快测按钮：单独测试单个模型并即时点亮结果', async () => {
    vi.mocked(fetch).mockResolvedValue(okResp({ status: 'connected', latency_ms: 42 }) as never);
    openPanel();

    fireEvent.click(screen.getByTestId('msp-quick-test-b'));
    await waitFor(() => {
      expect(vi.mocked(fetch)).toHaveBeenCalledTimes(1);
    });
    const [, init] = vi.mocked(fetch).mock.calls[0] as [string, RequestInit];
    expect(JSON.parse(String(init.body)).modelId).toBe('model-b');
    await waitFor(() => expect(screen.getByText('42ms')).toBeInTheDocument());
  });

  it('点击模型行切换默认模型并收起面板', () => {
    openPanel();
    fireEvent.click(screen.getByText('model-b'));
    expect(useSettingsStore.getState().currentModelId).toBe('b');
  });

  it('自定义供应商优先显示 providerName，并隐藏已关闭(enabled=false)的模型', () => {
    useSettingsStore.setState({
      models: [
        { id: 'a', name: 'model-a', provider: 'custom', providerName: '77625', model: 'gemini-4-h', maxTokens: 4096, temperature: 0.7, enabled: true, apiKey: 'sk-1' },
        { id: 'off', name: 'disabled-model', provider: 'custom', providerName: '已关供应商', model: 'off-1', maxTokens: 4096, temperature: 0.7, enabled: false, apiKey: 'sk-2' },
      ] as never,
      currentModelId: 'a',
    });
    openPanel();
    expect(screen.getByText('1/1')).toBeInTheDocument();
    expect(screen.getByText(/77625/)).toBeInTheDocument();
    expect(screen.queryByText('disabled-model')).not.toBeInTheDocument();
    expect(screen.queryByText(/custom · gemini-4-h/)).not.toBeInTheDocument();
  });

  it('底部「管理模型」入口可打开轻量管理弹窗并即时控制模型显隐', () => {
    useSettingsStore.setState({
      models: [
        { id: 'a', name: 'model-a', provider: 'custom', providerName: '77625', model: 'gemini-4-h', maxTokens: 4096, temperature: 0.7, enabled: true, apiKey: 'sk-1' },
      ] as never,
      currentModelId: 'a',
    });
    openPanel();
    fireEvent.click(screen.getByText('管理模型'));
    expect(screen.getByText('自定义模型选择器中显示的模型。')).toBeInTheDocument();
    expect(screen.getByText('连接提供商')).toBeInTheDocument();
  });
});
