// @vitest-environment jsdom
/**
 * T-366：模型下拉里「思考强度」那段说明可收起 / 展开（用户原话：「给下面的注释添加收起和展开」）。
 *
 * 断言用户能看见的东西：
 *   a. 默认收起：只留一行摘要（为什么：…），完整说明（怎么判 + 判据 + 两档含义）看不见；
 *   b. 点「展开说明」⇒ 完整说明出现、按钮变「收起说明」、aria-expanded=true；
 *   c. 点「收起说明」⇒ 回到收起态；
 *   d. 展开状态记在本机（localStorage: ai_effort_explain_expanded），重新挂载仍展开；
 *   e. 两档选择与「重新检测」在说明区之外，收起态照样可点；
 *   f. 键盘 Enter / Space 也能切换（无障碍）。
 *
 * 说明：antd 弹层在 jsdom 里停在进场动画的 opacity:0（rc-motion 不跑），
 * 所以 jest-dom 的 toBeVisible 会连祖先一起判 false —— 这里用 collapsed() 只判这一段的自身状态。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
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
  (window as any).ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
}

vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn().mockResolvedValue({
      data: {
        configuredModels: [
          {
            id: 'm-bin', config_id: 'm-bin', model_id: 'm-bin',
            provider: 'nvidia', reasoning_efforts: ['low', 'medium', 'high'],
          },
        ],
      },
    }),
  },
  unwrapData: (resp: any) => resp?.data ?? resp,
}));

// 探针结论固定「只有想 / 不想两档」，且结论已过期 → 面板里出现「重新检测」入口（同截图）
vi.mock('@/api/ai', () => ({
  fetchEffortProbe: vi.fn().mockResolvedValue({ verdict: 'binary', probedAt: 1 }),
  requestEffortProbe: vi.fn().mockResolvedValue({ verdict: 'binary', probedAt: 1 }),
}));

import { AIModelControl } from '../AIModelControl';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { resetEffortProbeStates } from '@/lib/effortSupport';
import { resetAutoThinking } from '@/lib/autoThinking';
import { requestEffortProbe } from '@/api/ai';
import { EFFORT_EXPLAIN_STORAGE_KEY } from '../effortExplainState';

const MODEL = {
  id: 'm-bin',
  name: 'nvidia/nemotron-3.5-lightning-30b-a3b',
  provider: 'nvidia',
  model: 'nvidia/nemotron-3.5-lightning-30b-a3b',
  maxTokens: 8192,
  temperature: 0.7,
  capabilities: ['chat'],
  apiKey: 'sk-test',
  reasoningEfforts: ['low', 'medium', 'high'],
};

/** 这一段是不是被收起了：自己或任一祖先 hidden / display:none 即算收起 */
function collapsed(el: HTMLElement): boolean {
  if (el.closest('[hidden]')) return true;
  let node: HTMLElement | null = el;
  while (node && node !== document.body) {
    if (window.getComputedStyle(node).display === 'none') return true;
    node = node.parentElement;
  }
  return false;
}

beforeEach(() => {
  resetAutoThinking();
  resetEffortProbeStates();
  window.localStorage.clear();
  vi.mocked(requestEffortProbe).mockClear();
  useSettingsStore.setState({
    models: [MODEL] as never,
    currentModelId: 'm-bin',
    reasoningEffort: 'auto',
    modelConnectionStatus: {},
    modelConnectionErrors: {},
    modelLatency: {},
    manuallyDisconnected: {},
  });
});

afterEach(() => {
  cleanup();
});

/** 挂载 + 点开模型下拉，等说明区的摘要行出现 */
async function openDropdown() {
  const utils = render(<AIModelControl />);
  fireEvent.click(await screen.findByTestId('model-select-trigger'));
  await screen.findByTestId('effort-explain-summary');
  return utils;
}

describe('a) 默认收起', () => {
  it('只留一行摘要（为什么：…），完整说明（怎么判 / 判据 / 两档含义）看不见', async () => {
    await openDropdown();

    const summary = screen.getByTestId('effort-explain-summary');
    expect(summary.textContent).toContain('为什么：');
    expect(summary.textContent).toContain('还没有发送过消息');
    // 收起 = 一行摘要（不换行，全句在 title 里）
    expect(summary.getAttribute('title')).toContain('为什么：');

    const detail = screen.getByTestId('effort-explain-detail');
    expect(detail).toHaveAttribute('hidden');
    expect(collapsed(detail)).toBe(true);

    const toggle = screen.getByTestId('effort-explain-toggle');
    expect(toggle).toHaveTextContent('展开说明');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');

    // 完整说明的每一块都还在（可展开），但默认不占视野
    expect(detail.textContent).toContain('怎么判：从上往下看');
    expect(detail.textContent).toContain('→ 想');
    expect(detail.textContent).toContain('会先想清楚再答');
    expect(collapsed(screen.getByTestId('thinking-model-truth'))).toBe(true);
    // 默认收起 = 没有本机记录（不写脏数据）
    expect(window.localStorage.getItem(EFFORT_EXPLAIN_STORAGE_KEY)).toBeNull();
  });
});

describe('b/c) 展开与收起', () => {
  it('点「展开说明」⇒ 说明出现、按钮变「收起说明」、aria-expanded=true', async () => {
    await openDropdown();
    fireEvent.click(screen.getByTestId('effort-explain-toggle'));

    const detail = screen.getByTestId('effort-explain-detail');
    expect(detail).not.toHaveAttribute('hidden');
    expect(collapsed(detail)).toBe(false);

    const toggle = screen.getByTestId('effort-explain-toggle');
    expect(toggle).toHaveTextContent('收起说明');
    expect(toggle).toHaveAttribute('aria-expanded', 'true');

    // 展开后完整内容可读：两档口径 / 怎么判 / 五条判据 / 两档含义
    const truth = screen.getByTestId('thinking-model-truth');
    expect(collapsed(truth)).toBe(false);
    expect(truth.textContent).toContain('提示要求');
    expect(screen.getByText('怎么判：从上往下看，第一条成立的就算结果')).toBeInTheDocument();
    expect(detail.textContent).toContain('→ 想');
    expect(detail.textContent).toContain('→ 不想');
    expect(detail.textContent).toContain('会先想清楚再答');
    expect(window.localStorage.getItem(EFFORT_EXPLAIN_STORAGE_KEY)).toBe('1');
  });

  it('点「收起说明」⇒ 回到收起态，并记住收起', async () => {
    await openDropdown();
    fireEvent.click(screen.getByTestId('effort-explain-toggle'));
    expect(collapsed(screen.getByTestId('effort-explain-detail'))).toBe(false);

    fireEvent.click(screen.getByTestId('effort-explain-toggle'));

    const detail = screen.getByTestId('effort-explain-detail');
    expect(detail).toHaveAttribute('hidden');
    expect(collapsed(detail)).toBe(true);
    const toggle = screen.getByTestId('effort-explain-toggle');
    expect(toggle).toHaveTextContent('展开说明');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(window.localStorage.getItem(EFFORT_EXPLAIN_STORAGE_KEY)).toBe('0');
  });
});

describe('d) 状态记住', () => {
  it('展开后重新挂载仍是展开（读 ai_effort_explain_expanded）', async () => {
    const first = await openDropdown();
    fireEvent.click(screen.getByTestId('effort-explain-toggle'));
    await waitFor(() => {
      expect(window.localStorage.getItem(EFFORT_EXPLAIN_STORAGE_KEY)).toBe('1');
    });
    first.unmount();

    render(<AIModelControl />);
    fireEvent.click(await screen.findByTestId('model-select-trigger'));
    const detail = await screen.findByTestId('effort-explain-detail');
    expect(collapsed(detail)).toBe(false);
    expect(screen.getByTestId('effort-explain-toggle')).toHaveTextContent('收起说明');
    expect(screen.getByTestId('effort-explain-toggle')).toHaveAttribute('aria-expanded', 'true');
  });

  it('收起后重新挂载仍是收起', async () => {
    await openDropdown();
    fireEvent.click(screen.getByTestId('effort-explain-toggle'));
    fireEvent.click(screen.getByTestId('effort-explain-toggle'));
    cleanup();

    render(<AIModelControl />);
    fireEvent.click(await screen.findByTestId('model-select-trigger'));
    const detail = await screen.findByTestId('effort-explain-detail');
    expect(collapsed(detail)).toBe(true);
    expect(screen.getByTestId('effort-explain-toggle')).toHaveTextContent('展开说明');
  });
});

describe('e) 折叠不影响两档选择与「重新检测」', () => {
  it('两档胶囊与「重新检测」都在说明区之外，收起态照样能点', async () => {
    await openDropdown();
    const detail = screen.getByTestId('effort-explain-detail');
    expect(collapsed(detail)).toBe(true);

    const probeButton = screen.getByTestId('effort-probe-button');
    expect(collapsed(probeButton)).toBe(false);
    expect(probeButton).toHaveTextContent('重新检测');
    expect(detail.contains(probeButton)).toBe(false);

    const section = screen.getByTestId('model-effort-section');
    const chips = Array.from(
      section.querySelectorAll('[data-testid="effort-chip"]'),
    ) as HTMLElement[];
    expect(chips.length).toBeGreaterThan(0);
    chips.forEach((chip) => {
      expect(detail.contains(chip)).toBe(false);
      expect(collapsed(chip)).toBe(false);
    });

    // 收起态点「重新检测」：请求真的发出，说明区仍是收起
    fireEvent.click(probeButton);
    await waitFor(() => expect(requestEffortProbe).toHaveBeenCalled());
    expect(collapsed(screen.getByTestId('effort-explain-detail'))).toBe(true);

    // 收起态点两档里的「关闭」：取值真的落进设置
    const off = chips.find((chip) => chip.getAttribute('data-effort') === 'off');
    expect(off).toBeTruthy();
    fireEvent.click(off as HTMLElement);
    await waitFor(() => expect(useSettingsStore.getState().reasoningEffort).toBe('off'));
  });
});

describe('f) 无障碍：键盘 Enter / Space 切换', () => {
  it('Enter 与 Space 都能切换，aria-expanded / aria-controls 同步', async () => {
    await openDropdown();
    const toggle = screen.getByTestId('effort-explain-toggle');
    const detail = screen.getByTestId('effort-explain-detail');
    expect(toggle).toHaveAttribute('aria-controls', detail.id);

    fireEvent.keyDown(toggle, { key: 'Enter' });
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(collapsed(detail)).toBe(false);

    fireEvent.keyDown(toggle, { key: ' ' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(collapsed(detail)).toBe(true);
  });
});
