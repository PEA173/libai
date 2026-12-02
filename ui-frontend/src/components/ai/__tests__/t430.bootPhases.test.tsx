// @vitest-environment jsdom
/**
 * T-430 · 首字之前那一行（T-441 收敛后的口径）
 *
 * 用户原话（当年）：「本次发送后是流式输出，但是前十多秒一直显示这个内容」。
 * T-430 当时的解法是**加层**：五档阶段名（启动 / 已就绪等待 / 准备 / 思考 / 生成）
 * + 用实测中位数预报「预计还需 N 秒」。
 *
 * T-441 按本体收回去（RunningStatus.tsx:20-40：一个运行指示 + 已用时，仅此而已）：
 * 阶段名和剩余时间都是额外发明的一层，剩余时间还是**猜的**——猜错就是撒谎。
 *
 * 所以本文件改成锁新契约（用例一个没少，每条都换成对应口径）：
 *  a) 首字前/事件断流：只有一行读数，秒数照涨（界面一直在动），没有阶段属性；
 *  b) 冷启动样本只记账、不再外发预测（模块不导出预测函数；DOM 里没有「预计」）；
 *  c) 首字前不空白：那一行本身就是可见文本，且不叠罗汉；
 *  d) 文案中性：不出现 DSH / 内核 / node / 进程这类内部实现名。
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { render, screen, act, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MessageTimelineBlock } from '../chat-renderer';
import { liveRunningText } from '../streamPresentation';
import { assistantRunningElapsed } from '@/design-system/copy/plainCopy';
import {
  BOOT_SAMPLE_KEY,
  bootMedianMs,
  bootSamples,
  pushBootSample,
} from '../bootEstimate';
import * as bootEstimateModule from '../bootEstimate';
import type { MessageTimelineItem } from '../../../api/ai';

beforeEach(() => {
  try { localStorage.clear(); } catch { /* 环境没有 localStorage 就是没有样本 */ }
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

/** 首字之前的占位段（api/ai.ts 在流一开就落它） */
const PLACEHOLDER: MessageTimelineItem[] = [{ kind: 'thinking', text: '' }];

/**
 * T-441：MessageTimelineBlock 不再收 engineReady —— 阶段名删掉之后，
 * 「引擎是否就绪」这一层没有消费者了（面板仍在消息上记着它，但不上屏）。
 * 这里刻意只传契约里的 props。
 */
function board(timeline: MessageTimelineItem[]) {
  return (
    <MessageTimelineBlock
      timeline={timeline}
      isDark={false}
      isStreaming
      contentClassName="ai-message-content"
    />
  );
}

const liveLine = () => (screen.getByTestId('assistant-live-status').textContent || '').trim();

describe('T-430 a) 首字之前只有一行读数，事件断流也在动', () => {
  it('请求刚发出（一条事件都没有）：一行「正在回复，已用时 0 秒」，没有阶段属性', () => {
    vi.useFakeTimers();
    render(board(PLACEHOLDER));
    expect(liveLine()).toBe(assistantRunningElapsed(0));
    expect(liveLine()).toBe('正在回复，已用时 0 秒');
    const node = screen.getByTestId('assistant-live-status');
    // 阶段概念已删：DOM 上既没有 data-stage，也没有旧的阶段行
    expect(node.getAttribute('data-stage')).toBeNull();
    expect(screen.queryByTestId('assistant-preparing')).toBeNull();
    expect(screen.queryByTestId('assistant-stage-hint')).toBeNull();
  });

  it('10 秒一个事件都没有：秒数照涨、阶段名不存在（所以也不会卡在某一档）', () => {
    vi.useFakeTimers();
    render(board(PLACEHOLDER));
    act(() => { vi.advanceTimersByTime(10000); });
    expect(liveLine()).toBe(assistantRunningElapsed(10));
    expect(screen.getAllByTestId('assistant-live-status')).toHaveLength(1);
  });

  it('第一条 thinking 到达 ⇒ 立刻变成步骤卡，运行读数仍只有一行（等待行退出）', () => {
    vi.useFakeTimers();
    const { rerender } = render(board(PLACEHOLDER));
    expect(screen.queryByTestId('assistant-steps')).toBeNull();
    rerender(board([{ kind: 'thinking', text: '先看伏笔有没有回收。' }]));
    expect(screen.getByTestId('assistant-steps')).toBeInTheDocument();
    expect(screen.getAllByTestId('assistant-live-status')).toHaveLength(1);
    expect(screen.queryByTestId('assistant-preparing')).toBeNull();
    expect(screen.queryByTestId('assistant-stage-hint')).toBeNull();
  });
});

describe('T-430 b) 冷启动样本只记账，不再外发「预计还剩几秒」', () => {
  it('没有样本 ⇒ 空账 + 中位数 null（没测过就说没测过，不编数字）', () => {
    expect(bootSamples()).toEqual([]);
    expect(bootMedianMs()).toBeNull();
  });

  it('样本落盘：最近 5 次、中位数取偶数个的中间两值平均', () => {
    const store = {
      data: new Map<string, string>(),
      getItem(k: string) { return this.data.get(k) ?? null; },
      setItem(k: string, v: string) { this.data.set(k, v); },
    };
    expect(bootMedianMs(store)).toBeNull();
    [8130, 8140, 8270].forEach((ms) => pushBootSample(ms, store));
    expect(bootSamples(store)).toEqual([8130, 8140, 8270]);
    expect(bootMedianMs(store)).toBe(8140);
    [12000, 13090].forEach((ms) => pushBootSample(ms, store));
    expect(bootSamples(store)).toHaveLength(5);
    expect(bootMedianMs(store)).toBe(8270);
    // 第 6 次挤掉最早的
    pushBootSample(9100, store);
    expect(bootSamples(store)).toEqual([8140, 8270, 12000, 13090, 9100]);
    // 不可能是启动的数字（0ms / 负数 / 一天）一律不收
    pushBootSample(0, store);
    pushBootSample(-5, store);
    pushBootSample(86400000, store);
    expect(bootSamples(store)).toHaveLength(5);
  });

  it('模块不再导出任何预测函数（旧契约 estimateRemainingSeconds 已删）', () => {
    expect(Object.keys(bootEstimateModule)).not.toContain('estimateRemainingSeconds');
    expect(typeof (bootEstimateModule as Record<string, unknown>).estimateRemainingSeconds).toBe('undefined');
  });

  it('假时钟推进 20 秒：界面上也只有已用时，没有半句「预计 / 还需」', () => {
    vi.useFakeTimers();
    [8130, 8140, 8270].forEach((ms) => pushBootSample(ms));
    render(board(PLACEHOLDER));
    const seen: string[] = [liveLine()];
    for (let i = 0; i < 5; i += 1) {
      act(() => { vi.advanceTimersByTime(1000); });
      seen.push(liveLine());
    }
    act(() => { vi.advanceTimersByTime(20000); });
    seen.push(liveLine());
    // 读数单调涨（秒数只增不减），且从头到尾都只是那一句
    expect(new Set(seen).size).toBe(seen.length);
    seen.forEach((text) => {
      expect(text).toBe(assistantRunningElapsed(Number(text.replace(/[^0-9]/g, ''))));
      expect(text).not.toMatch(/预计|还需|还要|剩余/);
    });
    expect(seen[0]).toBe(assistantRunningElapsed(0));
    expect(seen[seen.length - 1]).toBe(assistantRunningElapsed(25));
  });
});

describe('T-430 c) 首字前不空白：那一行就是可见文本', () => {
  it('占位段阶段：运行读数非空，且整块只有一个状态元素', () => {
    vi.useFakeTimers();
    render(board(PLACEHOLDER));
    expect(liveLine()).not.toBe('');
    expect(liveLine()).toContain('已用时');
    expect(screen.getAllByTestId('assistant-live-status')).toHaveLength(1);
    expect(screen.queryAllByTestId('assistant-stage-hint')).toHaveLength(0);
  });

  it('整块只有一处运行状态（不叠罗汉、不加新区域）', () => {
    vi.useFakeTimers();
    render(board(PLACEHOLDER));
    expect(screen.getAllByTestId('assistant-live-status')).toHaveLength(1);
    expect(screen.queryByTestId('assistant-stage-hint')).toBeNull();
    expect(screen.queryByTestId('assistant-preparing')).toBeNull();
  });
});

describe('T-430 d) 文案中性：不出现内部实现名', () => {
  it('运行读数各秒数都不含 DSH / 内核 / node / 进程', () => {
    const all = [0, 3, 9, 30].map((s) => liveRunningText(s)).join(' | ');
    expect(all).not.toMatch(/DSH|dsh/);
    expect(all).not.toMatch(/内核/);
    expect(all).not.toMatch(/node|Node/);
    expect(all).not.toMatch(/进程/);
    expect(all).toContain('已用时');
  });
});

describe('T-430 记录口径：冷启动样本属于本机实测账', () => {
  it('本地有样本时读得出中位数（这是本软件自己实测来的数，不是估的）', () => {
    try { localStorage.setItem(BOOT_SAMPLE_KEY, JSON.stringify([12000, 13090])); } catch { /* 忽略 */ }
    expect(bootMedianMs()).toBe(12545);
  });
});
