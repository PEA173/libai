// @vitest-environment jsdom
/**
 * T-219 闸门（读数这一半）：上下文用量必须是「有终态的」，不许永远停在「读取中…」。
 *
 * 实测现象：/ranking、/settings 上页面加载完 5 秒仍读作「上下文用量：读取中…」——
 * 那些页面没有选中模型（也没带 modelId），请求要么没发、要么回来了没落到终态。
 *
 * 三种终态各自一句话，DOM 上可分辨：
 *   · 窗口未识别（指定了模型，但它的窗口认不到）「上下文用量：未知（未识别到模型窗口）」
 *   · 未选择模型（压根没有可算的模型）        「上下文用量：未选择模型」
 *   · 读取失败（指定了模型，但这次没读到）    「上下文用量：读取失败（可点重试）」
 *
 * 反向验证靶子：把「未选择模型」改回「读取中…」⇒ b 红。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, cleanup, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

let respond: () => Promise<any> = async () => unknownBudget();

vi.mock('@/api/client', () => ({
  default: { get: () => respond() },
}));

import { ContextMeter } from '../ContextMeter';
import { BUDGET_TIMEOUT_MS, describeWindowSource, isWindowKnown } from '@/components/ContextBudgetBar';

/** 后端真实形状：窗口没识别到（T-214 口径） */
const unknownBudget = () => ({
  data: {
    context_limit: null,
    window: null,
    window_known: false,
    limit_source: 'unknown',
    reserved: 8000,
    used: 0,
    remaining: null,
    usage_pct: null,
    compression_status: 'unknown',
    auto_clear: true,
    details: {},
  },
});

/** 后端真实形状：窗口来自目录（T-219 新增的两级） */
const catalogBudget = (window: number, source: string) => ({
  data: {
    context_limit: window - 8000,
    window,
    window_known: true,
    limit_source: source,
    reserved: 8000,
    used: 0,
    remaining: window - 8000,
    usage_pct: 0,
    compression_status: 'normal',
    auto_clear: true,
    details: {},
  },
});

const terminal = () => screen.getByTestId('context-meter-unknown');

beforeEach(() => {
  cleanup();
  respond = async () => unknownBudget();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('T-219 上下文用量的三种终态', () => {
  it('a) 指定了模型但认不到窗口 ⇒ 未知（未识别到模型窗口）', async () => {
    render(<ContextMeter modelId="m-nowin" />);
    await waitFor(() => expect(terminal().textContent).toContain('未识别到模型窗口'));
    expect(terminal().getAttribute('data-meter-state')).toBe('unknown-window');
  });

  it('b) 没选模型 ⇒ 「未选择模型」，不是「读取中…」（反向验证靶子）', async () => {
    render(<ContextMeter />);
    await waitFor(() => expect(terminal().textContent).toContain('未选择模型'));
    expect(terminal().textContent).not.toContain('读取中');
    expect(terminal().getAttribute('data-meter-state')).toBe('no-model');
    // 一个数字都不许出现（没有窗口就没有百分比/上限）
    expect(document.body.textContent || '').not.toContain('%');
  });

  it('c) 指定了模型但请求失败 ⇒ 「读取失败（可点重试）」', async () => {
    respond = async () => {
      throw new Error('boom');
    };
    render(<ContextMeter modelId="m-broken" />);
    await waitFor(() => expect(terminal().textContent).toContain('读取失败'));
    expect(terminal().textContent).toContain('可点重试');
    expect(terminal().getAttribute('data-meter-state')).toBe('unreachable');
    // 中性人话：不回显端点名/错误码
    expect(terminal().textContent).not.toContain('/context/budget');
    expect(terminal().textContent).not.toContain('boom');
  });

  it('d) 请求一直不回来（超时）⇒ 落到「读取失败」，不许永远读取中', async () => {
    vi.useFakeTimers();
    respond = () => new Promise(() => {});
    render(<ContextMeter modelId="m-slow" />);

    expect(terminal().textContent).toContain('读取中');

    await act(async () => {
      vi.advanceTimersByTime(BUDGET_TIMEOUT_MS + 1);
    });

    expect(terminal().textContent).toContain('读取失败');
    expect(terminal().getAttribute('data-meter-state')).toBe('unreachable');
  });

  it('e) 三种终态互不相同（DOM 上分得清）', async () => {
    respond = async () => unknownBudget();
    render(<ContextMeter modelId="m-nowin" />);
    await waitFor(() => expect(terminal().textContent).toContain('未识别到模型窗口'));
    const unknownWindowText = terminal().textContent;

    cleanup();
    render(<ContextMeter />);
    await waitFor(() => expect(terminal().textContent).toContain('未选择模型'));
    const noModelText = terminal().textContent;

    cleanup();
    respond = async () => {
      throw new Error('boom');
    };
    render(<ContextMeter modelId="m-broken" />);
    await waitFor(() => expect(terminal().textContent).toContain('读取失败'));
    const failedText = terminal().textContent;

    expect(new Set([unknownWindowText, noModelText, failedText]).size).toBe(3);
  });
});

describe('T-219 目录来源也算「窗口已知」（否则数字白算）', () => {
  it('f) 声明 / models.dev / 内置三种来源都算已知；其它一律未知', () => {
    expect(isWindowKnown({ context_limit: 120_000, limit_source: 'model:m-1' } as any)).toBe(true);
    expect(isWindowKnown({ context_limit: 992_000, limit_source: 'catalog:models.dev' } as any)).toBe(true);
    expect(isWindowKnown({ context_limit: 123_072, limit_source: 'catalog:builtin' } as any)).toBe(true);
    // 反向验证靶子：旧后端的假兜底（default + 1M）不许被当成真实上限
    expect(isWindowKnown({ context_limit: 992_000, limit_source: 'default' } as any)).toBe(false);
    expect(isWindowKnown({ context_limit: null, limit_source: 'model:m-1' } as any)).toBe(false);
  });

  it('g) 来源标注是人话，且能区分三种来源', () => {
    expect(describeWindowSource('model:m-1')).toBe('模型自己声明');
    expect(describeWindowSource('catalog:models.dev')).toBe('模型目录');
    expect(describeWindowSource('catalog:builtin')).toBe('内置模型目录');
    expect(describeWindowSource('unknown')).toBe('未知');
    expect(describeWindowSource(undefined)).toBe('未知');
  });

  it('h) 目录来源的窗口照样出数字与来源行', async () => {
    respond = async () => catalogBudget(131_072, 'catalog:builtin');
    render(<ContextMeter modelId="m-cat" />);
    const meter = await screen.findByTestId('context-meter');
    // 目录来源的窗口照样出读数（紧凑写法：13.1 万 = 131,072）
    await waitFor(() => expect(meter.textContent).toContain('当前模型窗口 13.1 万'));
    expect(meter.textContent).toContain('上下文用量');
    expect(meter.textContent).not.toContain('未知');
  });
});
