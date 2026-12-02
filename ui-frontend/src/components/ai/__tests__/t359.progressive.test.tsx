// @vitest-environment jsdom
/**
 * T-359 · 输出粒度与渐进呈现
 *
 * 前提（见 docs/T-359-输出粒度与渐进呈现.md ①）：内核 headless 只给 step 粒度的
 * 正文 —— 一条 content 就是一个 step 的整段文字。所以「边想边出字」在渲染层实现：
 * 分帧揭示**同一段**文字，内容一个字都不改。
 *
 * 覆盖：b 中间态存在且最终逐字相等 / c 分帧途中来新内容不跳字不丢字 /
 * d 中断立即给全量不残留半帧 / e 思考计时文案来自 plainCopy /
 * f 首字前只有一行运行读数（T-441 收敛：无阶段名、无预计剩余） / 调速曲线。
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, act, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MessageTimelineBlock, ThinkingBlock } from '../chat-renderer';
import {
  assistantRunningElapsed,
  assistantThinkingElapsed,
} from '../../../design-system/copy/plainCopy';
import type { MessageTimelineItem } from '../../../api/ai';

/** 234 个字的正文（真实内容形态：中文整句，不为凑长度重复字符） */
const LONG =
  '他把油灯往前推了推，灯芯爆出一星细响。院子里那口老井还在冒白汽，像有人在下面低声说话。'
  + '母亲说过，井水凉，别在半夜去打水。他偏不信，提着桶走到井沿，低头只看见自己的一张脸，'
  + '脸后面还叠着一层看不清的影子。他数了三下，影子也跟着数了三下。桶放下去的时候，'
  + '绳子忽然松了，水声从很深的地方传上来，带着一点笑意。他退了两步，回头看屋里的灯，'
  + '灯还亮着，窗纸上却多了一个人的轮廓。井沿的木头湿透了，一按就往下陷，指缝里挤出黑水，凉得像铁。';

const rendered = (): HTMLElement => screen.getByTestId('assistant-streaming-text');
const shownLen = (): number => Number(rendered().getAttribute('data-shown-length'));

function board(timeline: MessageTimelineItem[], isStreaming: boolean) {
  return (
    <MessageTimelineBlock
      timeline={timeline}
      isDark={false}
      isStreaming={isStreaming}
      contentClassName="ai-message-content"
    />
  );
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('P0-5 · b/c/d 正文真流式呈现（不再二次假打字）', () => {
  it('b) 一段 234 字正文：到达即全量显示，与输入逐字相等', () => {
    expect(LONG.length).toBeGreaterThanOrEqual(200);
    render(board([{ kind: 'text', text: LONG }], true));

    // P0-5：内核发多少，界面就显示多少；不做 90 字/秒的前缀动画。
    expect(shownLen()).toBe(LONG.length);
    expect((rendered().textContent || '').replace('▊', '')).toBe(LONG);
  });

  it('c) 后一段 content 到达：立即追加，拼接结果 == 各段原文顺序拼接', () => {
    const part1 = '第一段：灯芯响了一声。';
    const part2 = '第二段：井水凉透了。';
    const { rerender } = render(board([{ kind: 'text', text: part1 }], true));
    expect(shownLen()).toBe(part1.length);

    rerender(board([{ kind: 'text', text: part1 + part2 }], true));
    expect(shownLen()).toBe(part1.length + part2.length);
    expect((rendered().textContent || '').replace('▊', '')).toBe(part1 + part2);
  });

  it('d) 流结束：光标收掉，正文保持全量，不残留半截', () => {
    const timeline: MessageTimelineItem[] = [{ kind: 'text', text: LONG }];
    const { container, rerender } = render(board(timeline, true));
    expect(shownLen()).toBe(LONG.length);

    rerender(board(timeline, false));
    const body = () => (container.querySelector('.ai-message-content') as HTMLElement).textContent || '';
    expect(container.querySelector('.ai-cursor')).toBeNull();
    expect(screen.queryByTestId('assistant-streaming-text')).toBeNull();
    expect(body()).toBe(LONG);
  });

  it('d2) 打开历史消息（挂载即完整）：第一帧就是全量', () => {
    const timeline: MessageTimelineItem[] = [{ kind: 'text', text: LONG }];
    const { container } = render(board(timeline, false));
    const body = container.querySelector('.ai-message-content') as HTMLElement;
    expect(body.textContent || '').toBe(LONG);
  });
});

describe('T-359 · e/f 在动反馈（首字前 + 思考）', () => {
  /* 旧契约（T-359/T-430）：首字之前显示「正在准备… N 秒」，还有启动/等待两档阶段名。
     新契约（T-441，本体 RunningStatus.tsx:20-40）：运行中只有**一行**——运行指示 + 已用时；
     没有阶段名、没有预计剩余。所以这里断言的是那一行的文案与「占位段不进步骤计数」。 */
  it('f) 首字之前（时间线只有占位段）：只有一行「正在回复，已用时 N 秒」，占位段不进步骤计数', () => {
    vi.useFakeTimers();
    render(board([{ kind: 'thinking', text: '' }], true));

    const row = screen.getByTestId('assistant-live-status');
    expect(assistantRunningElapsed(0)).toBe('正在回复，已用时 0 秒');
    expect(row).toHaveTextContent(assistantRunningElapsed(0));
    // 阶段名不是契约（已整条删除）：DOM 上连阶段属性都不该有
    expect(row.getAttribute('data-stage')).toBeNull();
    expect(screen.queryByTestId('assistant-preparing')).toBeNull();
    expect(screen.queryByTestId('assistant-steps')).toBeNull();

    act(() => { vi.advanceTimersByTime(3000); });
    expect(screen.getByTestId('assistant-live-status')).toHaveTextContent(assistantRunningElapsed(3));
  });

  it('e) 思考阶段：已用时按秒走字，文案来自 plainCopy（假时钟）', () => {
    vi.useFakeTimers();
    render(<ThinkingBlock thinking={'先判断节奏。'} isDark={false} isStreaming />);
    expect(screen.getByText(assistantThinkingElapsed(0))).toBeInTheDocument();

    act(() => { vi.advanceTimersByTime(8000); });
    expect(screen.getByText(assistantThinkingElapsed(8))).toBeInTheDocument();
    // 思考正文仍然实时可见（自动展开没被这次改造弄丢）
    expect(screen.getByTestId('thinking-body')).toHaveTextContent('先判断节奏。');
  });

  it('f2) 占位段填上思考正文后：它变成一步（步骤卡出现），运行读数仍然只有一行、不换名字', () => {
    vi.useFakeTimers();
    const { rerender } = render(board([{ kind: 'thinking', text: '' }], true));
    expect(screen.queryByTestId('assistant-steps')).toBeNull();

    rerender(board([{ kind: 'thinking', text: '先看伏笔是否回收。' }], true));
    expect(screen.getByTestId('assistant-steps')).toBeInTheDocument();
    // 事件换了阶段，读数不跟着换名字（阶段概念已删），且不叠出第二行
    expect(screen.getAllByTestId('assistant-live-status')).toHaveLength(1);
    expect(screen.getByTestId('assistant-live-status').textContent || '').toBe(assistantRunningElapsed(0));
  });
});
