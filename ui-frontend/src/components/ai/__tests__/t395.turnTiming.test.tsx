// @vitest-environment jsdom
/**
 * T-395 · 轮级耗时 + 轮级失败状态（a / c / f）
 *
 * 依据 docs/audit/ai-panel-parity.md Step 3（本体 TurnProcessNodeView.tsx:24-30）：
 * 整轮结束后给一行「用时 X」；**失败与停止不显示耗时**；
 * 有失败步骤时轮级要标出来，不许整轮只显示「完成」。
 */
import { describe, it, expect } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MessageTimelineBlock } from '../chat-renderer';
import {
  ASSISTANT_STEPS,
  assistantFailedSteps,
  assistantTurnElapsed,
} from '../../../design-system/copy/plainCopy';
import type { MessageTimelineItem } from '../../../api/ai';

const TEXT: MessageTimelineItem = { kind: 'text', text: '这就是这一轮的回答。' };

const okTool = (id: string): MessageTimelineItem => ({
  kind: 'tool',
  call: { id, name: 'lzh_read_chapter', status: 'success', summary: '读取第 3 章', duration_ms: 240 },
});

const badTool = (id: string): MessageTimelineItem => ({
  kind: 'tool',
  call: { id, name: 'win_bash', status: 'error', kind: 'code', error: 'Command failed: exit code 2' },
});

function board(timeline: MessageTimelineItem[], elapsedSeconds?: number, isStreaming = false) {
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

describe('T-395 a) 轮级「用时」', () => {
  it('a1) 桩 elapsed_s=12.4 ⇒ 界面出现「用时 12.4 秒」', () => {
    render(board([{ kind: 'thinking', text: '先定语气。' }, TEXT], 12.4));
    expect(ASSISTANT_STEPS).toBe('步骤');
    const line = screen.getByTestId('ai-turn-elapsed');
    expect(line).toHaveTextContent(assistantTurnElapsed(12.4));
    expect(line.textContent).toBe('用时 12.4 秒');
    cleanup();
  });

  it('a2) 没拿到实测秒数 ⇒ 不显示「用时」（不自己掐表充数）', () => {
    render(board([TEXT]));
    expect(screen.queryByTestId('ai-turn-elapsed')).toBeNull();
    expect(screen.queryByText(/用时/)).toBeNull();
    cleanup();
  });

  it('a3) 运行中不显示轮级用时（那是结算行，不是实时读数）', () => {
    render(board([TEXT], 12.4, true));
    expect(screen.queryByTestId('ai-turn-elapsed')).toBeNull();
    cleanup();
  });
});

describe('T-395 c) 停止 / 失败不显示用时', () => {
  it('c1) 停止：有正文但没有 elapsed ⇒ 只有正文，没有「用时」', () => {
    render(board([{ kind: 'text', text: '答了一半就停了。' }]));
    expect(screen.queryByTestId('ai-turn-elapsed')).toBeNull();
    cleanup();
  });

  it('c2) 失败步骤也不许把用时算成「完成」的样子：有用时 + 有失败 ⇒ 两句同时出现', () => {
    render(board([badTool('b1'), TEXT], 9.6));
    expect(screen.getByTestId('ai-turn-failed')).toHaveTextContent(assistantFailedSteps(1));
    expect(screen.getByTestId('ai-turn-elapsed')).toHaveTextContent(assistantTurnElapsed(9.6));
    cleanup();
  });
});

describe('T-395 f) 轮级失败状态', () => {
  it('f1) 一轮 2 步失败 ⇒ 轮级标「本轮 2 步失败」', () => {
    render(board([badTool('b1'), okTool('s1'), badTool('b2'), TEXT], 18.2));
    const meta = screen.getByTestId('ai-turn-meta');
    expect(meta.getAttribute('data-failed-steps')).toBe('2');
    expect(screen.getByTestId('ai-turn-failed').textContent).toBe('本轮 2 步失败');
    // 不许整轮显示「完成」
    expect(meta.textContent).not.toContain('完成');
    cleanup();
  });

  it('f2) 全成功 ⇒ 不标失败（轮级只留用时）', () => {
    render(board([okTool('s1'), okTool('s2'), TEXT], 6.0));
    expect(screen.queryByTestId('ai-turn-failed')).toBeNull();
    expect(screen.getByTestId('ai-turn-elapsed')).toHaveTextContent(assistantTurnElapsed(6.0));
    cleanup();
  });

  it('f3) 全成功且无耗时 ⇒ 连轮级行都不渲染（不制造空行）', () => {
    render(board([okTool('s1'), TEXT]));
    expect(screen.queryByTestId('ai-turn-meta')).toBeNull();
    cleanup();
  });

  it('f4) 运行中就已经能标出失败（不用等整轮结束）', () => {
    render(board([badTool('b1'), { kind: 'text', text: '继续答…' }], undefined, true));
    expect(screen.getByTestId('ai-turn-failed')).toHaveTextContent(assistantFailedSteps(1));
    cleanup();
  });
});
