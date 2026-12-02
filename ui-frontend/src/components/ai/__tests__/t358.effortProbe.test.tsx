// @vitest-environment jsdom
/**
 * T-358 d/e/f/g：按探针结论渲染档位（组件层，断言用户看得见的东西）。
 *
 * 断言口径：
 *   d) multi ⇒ 5 颗（自动/低/中/高/关闭）；binary ⇒ 3 颗（自动/想/关闭）；
 *      unknown ⇒ 按声明渲染，没声明就只有 自动/想/关闭 + 一行「尚未检测」；
 *   e) 上次选「高」而判定为二值 ⇒ 选中项变「想」，并留下「已按本模型能力调整」；
 *   f) 「检测该模型」只在未探 / 可重测时出现，点了会真跑（force），跑完界面跟着变；
 *   g) 文案是人话，不出现 reasoning_tokens / verdict / binary / multi 这类内部说法。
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

// 探针两个入口都换掉：本文件只验证"给定结论，界面怎么渲染 / 什么时候发请求"
const probeFetch = vi.fn();
const probeRequest = vi.fn();
vi.mock('@/api/ai', () => ({
  fetchEffortProbe: (...args: unknown[]) => probeFetch(...args),
  requestEffortProbe: (...args: unknown[]) => probeRequest(...args),
}));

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
  unwrapData: (resp: any) => resp?.data ?? resp,
}));

import { AIModelControl } from '../AIModelControl';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { EFFORT_PROBE_ADJUSTED } from '@/design-system/copy/plainCopy';
import {
  getEffortAdjustments,
  resetEffortProbeStates,
} from '@/lib/effortSupport';

const NOW_S = Math.floor(Date.now() / 1000);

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

function setModel(over: Record<string, unknown> = {}, effort = 'auto') {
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

async function section() {
  openPanel();
  return screen.findByTestId('model-effort-section');
}

function chips(): string[] {
  const node = screen.getByTestId('model-effort-section');
  return Array.from(node.querySelectorAll('[data-testid="effort-chip"]'))
    .map((el) => el.getAttribute('data-effort') || '');
}

function chipText(value: string): string {
  const node = screen.getByTestId('model-effort-section');
  const found = Array.from(node.querySelectorAll('[data-testid="effort-chip"]'))
    .find((el) => el.getAttribute('data-effort') === value) as HTMLElement | undefined;
  return found?.textContent || '';
}

beforeEach(() => {
  resetEffortProbeStates();
  probeFetch.mockReset();
  probeRequest.mockReset();
  probeFetch.mockResolvedValue({ verdict: 'unknown', probedAt: null });
  probeRequest.mockResolvedValue({ verdict: 'unknown', probedAt: NOW_S });
});

describe('d) 结论 → 档位集合', () => {
  it('multi：自动 / 低 / 中 / 高 / 关闭（5 颗），并说「低中高确实有差别」', async () => {
    probeFetch.mockResolvedValue({ verdict: 'multi', probedAt: NOW_S, cached: true });
    setModel({ reasoningEfforts: undefined });
    render(<AIModelControl />);
    await section();
    await waitFor(() => expect(chips()).toEqual(['auto', 'low', 'medium', 'high', 'off']));
    expect(screen.getByTestId('effort-probe-line').textContent).toContain('低中高确实有差别');
    expect(screen.getByTestId('model-effort-section').getAttribute('data-effort-verdict')).toBe('multi');
    // 多档已被证实：诚实口径那句「低中高差别不稳定」不再摆在这里
    expect(screen.queryByTestId('thinking-model-truth')).toBeNull();
  });

  it('binary：自动 / 想 / 关闭（3 颗），不再摆低中高', async () => {
    probeFetch.mockResolvedValue({ verdict: 'binary', probedAt: NOW_S, cached: true });
    setModel({ reasoningEfforts: ['low', 'medium', 'high'] });
    render(<AIModelControl />);
    await section();
    await waitFor(() => expect(chips()).toEqual(['auto', 'low', 'off']));
    expect(chipText('low')).toContain('想');
    expect(chipText('low')).not.toContain('低');
    expect(screen.getByTestId('effort-probe-line').textContent).toContain('「想 / 不想」两档');
    // 二值模型仍然保留诚实口径
    expect(screen.getByTestId('thinking-model-truth')).toBeInTheDocument();
  });

  it('unknown + 没声明：自动 / 想 / 关闭，并给一行「尚未检测」', async () => {
    setModel();
    render(<AIModelControl />);
    await section();
    await waitFor(() => expect(chips()).toEqual(['auto', 'low', 'off']));
    const line = screen.getByTestId('effort-probe-line');
    expect(line.textContent).toContain('尚未检测');
    expect(line.textContent).toContain('检测该模型');
    expect(line.getAttribute('data-probe-verdict')).toBe('unknown');
  });

  it('unknown + 模型声明了三档：照声明渲染（不擅自砍档）', async () => {
    setModel({ reasoningEfforts: ['low', 'medium', 'high'] });
    render(<AIModelControl />);
    await section();
    await waitFor(() => expect(chips()).toEqual(['auto', 'low', 'medium', 'high', 'off']));
    expect(chipText('high')).toContain('高');
  });
});

describe('e) 旧值收敛 + 留痕', () => {
  it('上次选「高」而判定为二值 ⇒ 选中项变「想」，并留下「已按本模型能力调整」', async () => {
    probeFetch.mockResolvedValue({ verdict: 'binary', probedAt: NOW_S, cached: true });
    setModel({ reasoningEfforts: ['low', 'medium', 'high'] }, 'high');
    render(<AIModelControl />);

    await waitFor(() => expect(useSettingsStore.getState().reasoningEffort).toBe('low'));
    const label = await screen.findByTestId('effort-current-label');
    expect(label.textContent).toContain('想');
    expect(label.getAttribute('data-effort')).toBe('low');

    await section();
    const note = await screen.findByTestId('effort-adjust-note');
    expect(note.textContent).toBe(EFFORT_PROBE_ADJUSTED);
    expect(note.getAttribute('data-adjust-from')).toBe('high');
    expect(note.getAttribute('data-adjust-to')).toBe('low');

    const trace = getEffortAdjustments();
    expect(trace.length).toBe(1);
    expect(trace[0]).toMatchObject({ modelId: 'm-nv', from: 'high', to: 'low' });
  });

  it('判定为二值但用户选的是「想」/「关闭」/「自动」时不打扰（不留痕）', async () => {
    probeFetch.mockResolvedValue({ verdict: 'binary', probedAt: NOW_S, cached: true });
    setModel({ reasoningEfforts: ['low', 'medium', 'high'] }, 'auto');
    render(<AIModelControl />);
    await section();
    await waitFor(() => expect(chips()).toEqual(['auto', 'low', 'off']));
    expect(useSettingsStore.getState().reasoningEffort).toBe('auto');
    expect(screen.queryByTestId('effort-adjust-note')).toBeNull();
    expect(getEffortAdjustments().length).toBe(0);
  });
});

describe('f) 「检测该模型」入口', () => {
  it('未探过：按钮在；点了会真跑（force），跑完界面按新结论变', async () => {
    render(<AIModelControl />);
    await section();
    const button = await screen.findByTestId('effort-probe-button');
    expect(button.textContent).toContain('检测该模型');

    // 首次选该模型时已经自动读过一次缓存并探过一次（未探出来）；这里只验证「手动点」这一路
    await waitFor(() => expect(probeRequest).toHaveBeenCalledTimes(1));
    probeRequest.mockClear();
    probeRequest.mockResolvedValue({ verdict: 'multi', probedAt: NOW_S });
    fireEvent.click(button);

    await waitFor(() => expect(probeRequest).toHaveBeenCalledTimes(1));
    expect(probeRequest.mock.calls[0][0]).toBe('m-nv');
    expect(probeRequest.mock.calls[0][1]).toBe('nvidia');
    expect(probeRequest.mock.calls[0][2]).toBe(true);

    await waitFor(() => expect(chips()).toEqual(['auto', 'low', 'medium', 'high', 'off']));
    expect(screen.getByTestId('effort-probe-line').textContent).toContain('低中高确实有差别');
  });

  it('结论是新的：不给重测入口（不为同一个结论付两次成本）', async () => {
    probeFetch.mockResolvedValue({ verdict: 'binary', probedAt: NOW_S, cached: true });
    setModel();
    render(<AIModelControl />);
    await section();
    await waitFor(() => expect(chips()).toEqual(['auto', 'low', 'off']));
    expect(screen.queryByTestId('effort-probe-button')).toBeNull();
  });

  it('结论过期（一小时以上）：给「重新检测」', async () => {
    probeFetch.mockResolvedValue({ verdict: 'multi', probedAt: NOW_S - 7200, cached: true });
    setModel();
    render(<AIModelControl />);
    await section();
    const button = await screen.findByTestId('effort-probe-button');
    expect(button.textContent).toContain('重新检测');
  });
});

describe('g) 文案是人话', () => {
  const BANNED = ['reasoning_tokens', 'verdict', 'binary', 'multi', 'unknown', 'probe_timeout'];

  it('面板里不出现内部字段名', async () => {
    probeFetch.mockResolvedValue({ verdict: 'binary', probedAt: NOW_S, cached: true });
    setModel({ reasoningEfforts: ['low', 'medium', 'high'] });
    render(<AIModelControl />);
    const node = await section();
    const text = (node.textContent || '').toLowerCase();
    for (const word of BANNED) expect(text).not.toContain(word);
    expect(text).toContain('想');
  });
});
