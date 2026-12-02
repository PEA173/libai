// @vitest-environment jsdom
/**
 * T-355 d) 界面显示「自动（本次：想 / 不想）」与「为什么」一行，并把判据表摊开。
 *
 * 断言用户能看见的东西：
 *   1. 收起态直接写结论（不是让人猜"自动"到底怎么判的）；
 *   2. 弹层/面板里有「为什么」一行（命中哪条判据）；
 *   3. 整张判据表都在，且文案不出现内部说法。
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

vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn().mockResolvedValue({
      data: {
        configuredModels: [
          { id: 'm-nv', config_id: 'm-nv', model_id: 'm-nv', provider: 'nvidia', reasoning_efforts: ['low', 'medium', 'high'] },
        ],
      },
    }),
  },
  unwrapData: (resp: any) => resp?.data ?? resp,
}));

import { AIModelControl } from '../AIModelControl';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { AUTO_THINKING_RULES, judgeForSend, resetAutoThinking } from '@/lib/autoThinking';

const MODEL = {
  id: 'm-nv',
  name: 'nvidia/nemotron-3.5-lightning-30b-a3b',
  provider: 'nvidia',
  model: 'nvidia/nemotron-3.5-lightning-30b-a3b',
  maxTokens: 8192,
  temperature: 0.7,
  capabilities: ['chat'],
  apiKey: 'sk-test',
  reasoningEfforts: ['low', 'medium', 'high'],
};

const BANNED = ['档位', 'Auto', 'auto ', 'tier', 'router-laya'];

beforeEach(() => {
  resetAutoThinking();
  useSettingsStore.setState({
    models: [MODEL] as never,
    currentModelId: 'm-nv',
    reasoningEffort: 'auto',
    modelConnectionStatus: {},
    modelConnectionErrors: {},
    modelLatency: {},
    manuallyDisconnected: {},
  });
});

describe('d) 收起态：自动（本次：想 / 不想）', () => {
  it('还没发过消息：只显示「自动」，但「为什么」一行不留空（下一条现场判）', async () => {
    render(<AIModelControl />);
    const label = await screen.findByTestId('effort-current-label');
    await waitFor(() => expect(label.textContent).toContain('自动'));
    expect(label.textContent).not.toContain('本次');
    expect(label.getAttribute('data-auto-verdict')).toBe('none');
    fireEvent.click(screen.getByTestId('model-select-trigger'));
    const why = await screen.findByTestId('auto-verdict-why');
    expect(why.textContent).toContain('为什么：');
    expect(screen.getByTestId('auto-verdict-line').textContent).toContain('下一条消息');
  });

  it('判定为想：显示「自动（本次：想）」，为什么一行写着命中哪条判据', async () => {
    judgeForSend({ text: '请分析一下为什么这一幕让人出戏，给出三种改法并对比利弊。' });
    render(<AIModelControl />);
    const label = await screen.findByTestId('effort-current-label');
    await waitFor(() => expect(label.textContent).toContain('自动（本次：想）'));
    expect(label.getAttribute('data-auto-verdict')).toBe('think');
    fireEvent.click(screen.getByTestId('model-select-trigger'));
    const line = await screen.findByTestId('auto-verdict-line');
    expect(line.textContent).toContain('为什么：');
    expect(line.textContent).toContain('分析类词');
  });

  it('判定为不想：显示「自动（本次：不想）」，为什么一行说明它很短', async () => {
    judgeForSend({ text: '在吗' });
    render(<AIModelControl />);
    const label = await screen.findByTestId('effort-current-label');
    await waitFor(() => expect(label.textContent).toContain('自动（本次：不想）'));
    expect(label.getAttribute('data-auto-verdict')).toBe('fast');
    fireEvent.click(screen.getByTestId('model-select-trigger'));
    const line = await screen.findByTestId('auto-verdict-line');
    expect(line.textContent).toContain('很短');
  });

  it('判据表整张都在（五条），且不出现内部说法', async () => {
    render(<AIModelControl />);
    fireEvent.click(await screen.findByTestId('model-select-trigger'));
    const why = await screen.findByTestId('auto-verdict-why');
    for (const rule of AUTO_THINKING_RULES) {
      expect(why.textContent).toContain(rule.criterion);
    }
    expect(why.textContent).toContain('→ 想');
    expect(why.textContent).toContain('→ 不想');
    for (const word of BANNED) expect(why.textContent).not.toContain(word);
  });

  it('诚实口径常驻：面板里写明这台模型真实只有想 / 不想两档（不留假档）', async () => {
    render(<AIModelControl />);
    fireEvent.click(await screen.findByTestId('model-select-trigger'));
    const truth = await screen.findByTestId('thinking-model-truth');
    expect(truth.textContent).toContain('想 / 不想');
    expect(truth.textContent).toContain('提示要求');
    for (const word of BANNED) expect(truth.textContent).not.toContain(word);
  });

  it('选择「高」时不再显示自动结论（判定只属于自动这一档）', async () => {
    judgeForSend({ text: '在吗' });
    useSettingsStore.setState({ reasoningEffort: 'high' });
    render(<AIModelControl />);
    const label = await screen.findByTestId('effort-current-label');
    await waitFor(() => expect(label.textContent).toContain('高'));
    expect(label.textContent).not.toContain('本次');
    fireEvent.click(screen.getByTestId('model-select-trigger'));
    expect(screen.queryByTestId('auto-verdict-why')).toBeNull();
  });
});
