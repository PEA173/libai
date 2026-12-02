// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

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

// /ai/models 下发「未声明档位」的模型（reasoning_efforts = []）
// aiClient 也给桩（T-358 探针走 aiClient）：固定判「未检测」，本文件断言的才是
// 「未声明 + 未检测」这一种确定的界面状态，而不是"桩崩了导致的某种状态"。
vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn().mockResolvedValue({
      data: {
        configuredModels: [
          {
            id: 'm-custom', config_id: 'm-custom', model_id: 'm-custom',
            provider: 'custom', reasoning_efforts: [],
          },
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
import { resolveReasoningEffort } from '@/lib/reasoning';

const UNDECLARED_MODEL = {
  id: 'm-custom', name: 'custom-model', provider: 'custom', model: 'custom-model',
  maxTokens: 4096, temperature: 0.7, capabilities: ['chat'], apiKey: 'sk-test',
};

beforeEach(() => {
  useSettingsStore.setState({
    models: [UNDECLARED_MODEL] as never,
    currentModelId: 'm-custom',
    reasoningEffort: '',
    modelConnectionStatus: {},
    modelConnectionErrors: {},
    modelLatency: {},
    manuallyDisconnected: {},
  });
});

describe('AIModelControl · 未声明档位的模型（T-018c，T-343 并入模型下拉）', () => {
  it('首启（未选择过）默认「自动」，且自动目前解析为不发送', async () => {
    render(<AIModelControl />);
    const trigger = await screen.findByTestId('model-select-trigger');
    // 默认落成 auto（T-343）
    await waitFor(() => expect(useSettingsStore.getState().reasoningEffort).toBe('auto'));
    expect(trigger).toHaveTextContent('· 自动');
    // auto 在请求装配层解析为 off = 不发送（判定结果缺失时按默认发）
    expect(resolveReasoningEffort(UNDECLARED_MODEL as never, useSettingsStore.getState().reasoningEffort, false)).toBe('off');
    // 原来的独立强度控件不再渲染
    expect(screen.queryByTestId('reasoning-effort-generic')).toBeNull();
    expect(screen.queryByTestId('reasoning-effort-button')).toBeNull();
    expect(screen.queryByText('不支持档位选择')).toBeNull();
  });

  // 新契约（T-358 §6「unknown + 无声明 ⇒ 自动 · 深度思考 · 关闭」）：这一档在界面上叫「深度思考」，
  // 取值仍是 low（THINK_ONLY_LEVEL，thinking on + 无附加提示）。所以合成显示是「模型 · 深度思考」，
  // 不是「模型 · 低」—— 低/中/高只在探针判 multi 之后才出现。
  it('在下拉第二段选唯一的「深度思考」档后合成显示「模型 · 深度思考」，取值仍是 low', async () => {
    render(<AIModelControl />);
    const trigger = await screen.findByTestId('model-select-trigger');
    fireEvent.click(trigger);
    const section = await screen.findByTestId('model-effort-section');
    const lowChip = Array.from(section.querySelectorAll('[data-testid="effort-chip"]'))
      .find((el) => el.getAttribute('data-effort') === 'low') as HTMLElement;
    fireEvent.click(lowChip);
    await waitFor(() => {
      expect(useSettingsStore.getState().reasoningEffort).toBe('low');
    });
    expect(screen.getByTestId('effort-current-label')).toHaveTextContent('深度思考');
    expect(resolveReasoningEffort(UNDECLARED_MODEL as never, 'low', false)).toBe('low');
  });
});
