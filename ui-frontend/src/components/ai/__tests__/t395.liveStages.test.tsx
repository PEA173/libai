// @vitest-environment jsdom
/**
 * T-395 · 运行中的实时读数（b）—— T-441 收敛后的口径
 *
 * 依据 docs/audit/ai-panel-parity.md Step 3 与本体 RunningStatus.tsx:20-40：
 * 运行中要**一直有实时读数**，而且只有**一个**指示器 + 已用时。
 *
 * 旧契约（T-395 自己长出来的那一层，已被 T-441 整条删除）：
 *   五档阶段名 preparing / booting / waiting / thinking / generating，
 *   每档一句「正在准备… N 秒」「正在思考… N 秒」……
 * 新契约：
 *   一行、一句话、一个读数 —— {@link liveRunningText}，逐字来自 plainCopy 的
 *   {@link assistantRunningElapsed}；不按事件切阶段、不预报剩余时间。
 *
 * 三条不变式（也是本文件的断言口径）：
 * - 读数**只由本地计时器给**：事件断流也照样涨；
 * - **不叠罗汉**：任何时刻页面上只有一行运行读数；
 * - 阶段概念已删：DOM 上既没有 data-stage，也没有 assistant-preparing / assistant-stage-hint。
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, act, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MessageTimelineBlock } from '../chat-renderer';
import { liveRunningText } from '../streamPresentation';
import { assistantRunningElapsed, assistantTurnElapsed } from '@/design-system/copy/plainCopy';
import type { MessageTimelineItem } from '../../../api/ai';

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function board(timeline: MessageTimelineItem[], isStreaming = true, elapsedSeconds?: number) {
  return (
    <MessageTimelineBlock
      timeline={timeline}
      isDark={false}
      isStreaming={isStreaming}
      elapsedSeconds={elapsedSeconds}
      contentClassName="ai-message-content"
    />
  );
}

const live = () => screen.getByTestId('assistant-live-status');
const liveTextOf = () => (screen.getByTestId('assistant-live-status').textContent || '').trim();

describe('T-395/T-441 · 运行读数（纯函数）', () => {
  it('唯一口径：逐字来自 plainCopy 的 assistantRunningElapsed，只说「正在回复 + 已用时」', () => {
    expect(liveRunningText(3)).toBe(assistantRunningElapsed(3));
    expect(liveRunningText(3)).toBe('正在回复，已用时 3 秒');
    expect(liveRunningText(0)).toBe('正在回复，已用时 0 秒');
  });

  it('不再有阶段名、也不再预报剩余时间（旧契约整条删除）', () => {
    const texts = [0, 1, 9, 30].map(liveRunningText).join(' | ');
    // 五个旧阶段词一个都不许回来
    expect(texts).not.toMatch(/正在准备|正在启动|引擎已就绪|正在思考|正在生成/);
    // 也不许出现任何「还要 / 还需 / 预计 / 剩余」的预估
    expect(texts).not.toMatch(/预计|还需|还要|剩余/);
    expect(texts).toContain('已用时');
  });
});

describe('T-395 b) 假时钟推进：秒数一路涨，界面一直在动', () => {
  it('秒数由本地计时器给：1 秒 → 3 秒，读数跟着涨且不归零', () => {
    vi.useFakeTimers();
    render(board([{ kind: 'thinking', text: '' }]));
    expect(liveTextOf()).toBe(assistantRunningElapsed(0));

    act(() => { vi.advanceTimersByTime(1000); });
    expect(liveTextOf()).toBe(assistantRunningElapsed(1));

    act(() => { vi.advanceTimersByTime(2000); });
    expect(liveTextOf()).toBe(assistantRunningElapsed(3));

    act(() => { vi.advanceTimersByTime(1000); });
    expect(liveTextOf()).toBe(assistantRunningElapsed(4));
  });

  it('事件换阶段（思考 → 正文）：读数不换名字、也不归零', () => {
    vi.useFakeTimers();
    const { rerender } = render(board([{ kind: 'thinking', text: '' }]));
    act(() => { vi.advanceTimersByTime(3000); });
    expect(liveTextOf()).toBe(assistantRunningElapsed(3));

    rerender(board([{ kind: 'thinking', text: '先看伏笔有没有回收。' }]));
    expect(liveTextOf()).toBe(assistantRunningElapsed(3));

    rerender(board([
      { kind: 'thinking', text: '先看伏笔有没有回收。' },
      { kind: 'text', text: '回收了两处。' },
    ]));
    expect(liveTextOf()).toBe(assistantRunningElapsed(3));
    act(() => { vi.advanceTimersByTime(1000); });
    expect(liveTextOf()).toBe(assistantRunningElapsed(4));
  });

  it('阶段之间不会同时出现两行读数（一行到底，不叠罗汉）', () => {
    vi.useFakeTimers();
    render(board([{ kind: 'text', text: '已经开始输出。' }]));
    expect(screen.getAllByTestId('assistant-live-status')).toHaveLength(1);
    expect(screen.queryByTestId('assistant-preparing')).toBeNull();
    expect(screen.queryByTestId('assistant-stage-hint')).toBeNull();
    expect(live().getAttribute('data-stage')).toBeNull();
  });

  it('流结束后读数消失（结算行接手，用时来自这一轮的实测值）', () => {
    vi.useFakeTimers();
    const timeline: MessageTimelineItem[] = [{ kind: 'text', text: '答完了。' }];
    const { rerender } = render(board(timeline));
    expect(screen.getByTestId('assistant-live-status')).toBeInTheDocument();
    rerender(board(timeline, false, 7.5));
    expect(screen.queryByTestId('assistant-live-status')).toBeNull();
    expect(screen.getByTestId('ai-turn-elapsed').textContent).toBe(assistantTurnElapsed(7.5));
    expect(screen.getByTestId('ai-turn-elapsed').textContent).toBe('用时 7.5 秒');
  });
});
