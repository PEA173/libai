// @vitest-environment jsdom
/**
 * T-214 闸门：上下文上限跟着**当前模型**的真实窗口走；窗口未知就显示「未知」，不许假装 1M。
 *
 * 用户原话：「上下文 0% (2k/1M)，这个上下文是窗口的上下文吗？会影响当前选择的模型的自身的
 * 上下文么？如不会那我认为应该可以增大到无限，你认为呢？」
 *
 *   a. 已知窗口 128k / 预留 8k ⇒ 上限 120k，界面上说得清「当前模型窗口 12.8 万（扣除预留 8 千）」
 *   b. 窗口未知 ⇒ 只显示「未知（未识别到模型窗口）」，一个上限数字/百分比都不出现
 *   c. 百分比 = 真实已用 ÷ 可用上限，逐位可复算
 *   d. 估算超上限 ⇒ 出现「建议分块/摘要」，剩余夹到 0，不崩、不出现负剩余
 *   e. 换模型（窗口不同）⇒ 上限跟着变，无需刷新
 *   f. 悬浮说明里有「上限来自模型本身」与「越大越慢越贵」
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

let respond: (cfg: any) => any = () => knownBudget(128_000);
const getMock = vi.fn(async (_url: string, cfg?: any) => ({ data: respond(cfg) }));

vi.mock('@/api/client', () => ({
  default: { get: (...args: unknown[]) => getMock(...(args as [string, any])) },
}));

import { ContextMeter } from '../ContextMeter';
import { computeContextUsage, remainingAfterUse } from '@/components/ContextBudgetBar';

// antd 的 Tooltip 依赖 ResizeObserver；jsdom 没有，打个空桩（与仓库其它用例同一手法）
class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = ROStub;

/** /context/budget 的真实形状：上限 = 窗口 − 预留，来源标 model:<id> */
const knownBudget = (window: number, reserved = 8_000, extra: Record<string, unknown> = {}) => ({
  context_limit: window - reserved,
  window,
  window_known: true,
  limit_source: 'model:m-test',
  reserved,
  used: 0,
  remaining: window - reserved,
  usage_pct: 0,
  compression_status: 'normal',
  auto_clear: true,
  details: {},
  ...extra,
});

/** 模型没声明窗口：后端一律给 null + limit_source=unknown（旧实现这里会塞 1M） */
const unknownBudget = () => ({
  context_limit: null,
  window: null,
  window_known: false,
  limit_source: 'unknown',
  reserved: 8_000,
  used: 0,
  remaining: null,
  usage_pct: null,
  compression_status: 'unknown',
  auto_clear: true,
  details: {},
});

/** 一条带服务商真实 usage 的消息（真实已发生消耗的唯一来源） */
const messageWithUsage = (totalTokens: number) => ({
  content: '正文…',
  usage: { promptTokens: totalTokens, completionTokens: 0, totalTokens },
});

beforeEach(() => {
  cleanup();
  getMock.mockReset();
  respond = () => knownBudget(128_000);
});

describe('T-214 上下文上限跟随当前模型窗口', () => {
  it('a) 模型声明 128k、预留 8k ⇒ 上限 120k，并写清「当前模型窗口」', async () => {
    render(<ContextMeter modelId="m-test" messages={[messageWithUsage(60_000)]} />);

    const meter = await screen.findByTestId('context-meter');
    await waitFor(() => expect(meter.textContent).toContain('当前模型窗口'));

    // 60k / (128k − 8k) = 50%
    expect(meter.textContent).toContain('50%');
    expect(meter.textContent).toContain('已用 6 万');
    expect(meter.textContent).toContain('当前模型窗口 12.8 万');
    expect(meter.textContent).toContain('扣除预留 8 千');
    // 旧的假上限不许回来
    expect(meter.textContent).not.toContain('上限 100 万');
    expect(meter.textContent).not.toContain('1M');
  });

  it('b) 未识别到模型窗口 ⇒ 显示「未知（未识别到模型窗口）」，不出现任何上限数字', async () => {
    respond = () => unknownBudget();
    render(<ContextMeter modelId="m-nowin" messages={[messageWithUsage(2_000)]} />);

    const unknown = await screen.findByTestId('context-meter-unknown');
    await waitFor(() => expect(unknown.textContent).toContain('未识别到模型窗口'));
    expect(unknown.textContent).toContain('未知');

    const body = document.body.textContent || '';
    expect(body).not.toContain('%');
    expect(body).not.toContain('100 万');
    expect(body).not.toContain('1M');
    expect(body).not.toContain('1000000');
    expect(body).not.toContain('上限');
  });

  it('b2) 旧后端形状（limit_source:default + 1M 兜底）同样按「未知」处理，不认这个假上限', async () => {
    // 反向验证靶子②：后端万一退回「拿不到就报 1M」，界面也不许把它当真实上限
    respond = () => ({
      context_limit: 1_000_000,
      reserved: 8_000,
      used: 0,
      remaining: 992_000,
      usage_pct: 0,
      compression_status: 'normal',
      auto_clear: true,
      details: {},
      limit_source: 'default',
    });
    render(<ContextMeter modelId="m-legacy" messages={[messageWithUsage(2_000)]} />);

    const unknown = await screen.findByTestId('context-meter-unknown');
    await waitFor(() => expect(unknown.textContent).toContain('未识别到模型窗口'));
    expect(document.body.textContent || '').not.toContain('100 万');
    expect(document.body.textContent || '').not.toContain('%');
  });

  it('c) 百分比按真实已用 ÷ 可用上限算，数值可复算', async () => {
    render(<ContextMeter modelId="m-test" messages={[messageWithUsage(30_000)]} />);

    const meter = await screen.findByTestId('context-meter');
    await waitFor(() => expect(meter.textContent).toContain('25%'));

    // 30k / 120k = 25%，与纯函数同一口径
    expect(Math.round((30_000 / 120_000) * 100)).toBe(25);
    expect(computeContextUsage({ actualTokens: 30_000, contextLimit: 120_000 }).pct).toBe(25);
    expect(meter.textContent).toContain('25%');
  });

  it('d) 估算超过上限 ⇒ 出现「建议分块/摘要」，不崩、不出现负剩余', async () => {
    render(<ContextMeter modelId="m-test" messages={[messageWithUsage(500_000)]} />);

    const meter = await screen.findByTestId('context-meter');
    await waitFor(() => expect(screen.getByTestId('context-over-limit-badge')).toBeInTheDocument());

    expect(screen.getByTestId('context-over-limit-badge').textContent).toContain('建议分块/摘要');
    // 封顶 100%，不出现 >100% 或负剩余
    expect(meter.textContent).toContain('100%');
    expect(remainingAfterUse(500_000, 120_000)).toBe(0);
    expect(meter.textContent).not.toContain('-');
  });

  it('e) 换模型（窗口不同）⇒ 上限跟着变，无需刷新', async () => {
    respond = (cfg: any) =>
      cfg?.params?.model_id === 'm-200k' ? knownBudget(200_000) : knownBudget(128_000);

    const { rerender } = render(<ContextMeter modelId="m-128k" messages={[messageWithUsage(1_000)]} />);
    const meter = await screen.findByTestId('context-meter');
    await waitFor(() => expect(meter.textContent).toContain('当前模型窗口 12.8 万'));

    rerender(<ContextMeter modelId="m-200k" messages={[messageWithUsage(1_000)]} />);
    await waitFor(() => expect(meter.textContent).toContain('当前模型窗口 20 万'));
    expect(meter.textContent).not.toContain('当前模型窗口 12.8 万');
    expect(getMock.mock.calls.some((c) => c[1]?.params?.model_id === 'm-200k')).toBe(true);
  });

  it('f) 悬浮说明里写明「上限来自模型本身」与「越大越慢越贵」', async () => {
    render(<ContextMeter modelId="m-test" messages={[messageWithUsage(6_000)]} />);

    const meter = await screen.findByTestId('context-meter');
    await waitFor(() => expect(meter.textContent).toContain('当前模型窗口'));
    fireEvent.mouseEnter(meter.firstElementChild as HTMLElement);

    await waitFor(() => expect(document.body.textContent || '').toContain('上限来自模型本身'));
    const body = document.body.textContent || '';
    expect(body).toContain('越大越慢越贵');
    // 口径链：窗口 − 预留 = 可用上限，三个数字都在说明里出现
    expect(body).toContain('当前模型窗口');
    expect(body).toContain('可用上限');
  });
});
