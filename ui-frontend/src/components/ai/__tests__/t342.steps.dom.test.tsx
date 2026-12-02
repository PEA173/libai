// @vitest-environment jsdom
/**
 * T-342：步骤卡片的**交互**守卫（点开/收起需要真 DOM，故用 jsdom）
 *
 * 与 t342.steps.ssr.test.tsx 分工：那边锁结构与文案（node 环境、毫秒级），
 * 这边锁交互：思考卡点开有全文、工具卡参数可展开、步骤可整体收起。
 */
import { describe, it, expect } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import type { MessageTimelineItem } from '../../../api/ai';
import { MessageTimelineBlock } from '../chat-renderer';
// 文案按字面断言：交互用例只负责「点开/收起」，文案真源由 SSR 用例锁
const THINKING_TITLE = '思考过程';
const STEPS_HIDE = '收起步骤';
const STEPS_SHOW = '展开步骤';

describe('T-342 交互：思考卡默认折叠、点开有全文', () => {
  it('点一下展开，再点一下收起', () => {
    const timeline: MessageTimelineItem[] = [{ kind: 'thinking', text: '先看结构，再决定改哪里。' }];
    render(<MessageTimelineBlock timeline={timeline} isDark={false} contentClassName="ai-message-content" />);

    const card = screen.getByTestId('assistant-step-thinking');
    expect(card.textContent).toContain(THINKING_TITLE);
    expect(card.getAttribute('aria-expanded')).toBe('false');
    expect(screen.queryByTestId('thinking-body')).toBeNull();

    fireEvent.click(card);
    expect(screen.getByTestId('thinking-body').textContent).toContain('先看结构');
    expect(card.getAttribute('aria-expanded')).toBe('true');

    fireEvent.click(card);
    expect(screen.queryByTestId('thinking-body')).toBeNull();
  });
});

describe('T-342 交互：工具卡参数可展开', () => {
  it('点开看到参数与结果详情', () => {
    const timeline: MessageTimelineItem[] = [{
      kind: 'tool',
      call: {
        id: 'call-1',
        name: 'lzh_browser_open',
        status: 'success',
        arguments: { url: 'http://127.0.0.1:5200' },
        result: 'title: 梨最好食 - 小说创作软件',
        duration_ms: 1200,
        kind: 'tool',
        summary: 'http://127.0.0.1:5200',
      },
    }];
    render(<MessageTimelineBlock timeline={timeline} isDark={false} />);

    const card = screen.getByTestId('assistant-step-tool');
    expect(card.textContent).toContain('lzh_browser_open');
    expect(screen.queryByTestId('assistant-step-details')).toBeNull();

    fireEvent.click(card);
    const details = screen.getByTestId('assistant-step-details');
    expect(details.textContent).toContain('http://127.0.0.1:5200');
    expect(details.textContent).toContain('梨最好食');
  });

  // T-442 ①：失败一步也**默认收起**（本体 use-disclosure.ts:11-13），
  // 可发现性靠折叠摘要里的中性文案 + 退出码，展开权归用户；展开区仍过滤堆栈行。
  it('失败一步默认收起：摘要里是中性文案；点开看详情，展开区里也不出现堆栈', () => {
    const timeline: MessageTimelineItem[] = [{
      kind: 'tool',
      call: {
        id: 'call-3',
        name: 'lzh_browser_open',
        status: 'error',
        arguments: { url: 'http://127.0.0.1:5200' },
        error: 'Traceback (most recent call last): KeyError boom',
        result: '未执行：读取服务暂时不可用，请稍后再试',
      },
    }];
    render(<MessageTimelineBlock timeline={timeline} isDark={false} />);
    // 默认收起，但摘要里已经写着那句中性文案（用户不必点开就知道错在哪一类）
    expect(screen.queryByTestId('assistant-step-details')).toBeNull();
    const summary = screen.getByTestId('assistant-step-summary');
    expect(summary.textContent).toContain('请稍后再试');
    expect(summary.textContent).not.toContain('Traceback');
    // 点开看详情：展开区里也过滤掉了堆栈行
    fireEvent.click(screen.getByTestId('assistant-step-tool'));
    const details = screen.getByTestId('assistant-step-details');
    expect(details.textContent).toContain('请稍后再试');
    expect(details.textContent).not.toContain('Traceback');
    // 再点一次收起（展开权归用户）
    fireEvent.click(screen.getByTestId('assistant-step-tool'));
    expect(screen.queryByTestId('assistant-step-details')).toBeNull();
  });
});

describe('T-342 交互：步骤整体收起后只剩最终回答', () => {
  it('点步骤头收起，正文仍在、卡片消失', () => {
    const timeline: MessageTimelineItem[] = [
      { kind: 'thinking', text: '想一下' },
      { kind: 'tool', call: { id: 't1', name: 'lzh_read_chapter', status: 'success' } },
      { kind: 'text', text: '最终回答在这里。' },
    ];
    const { container } = render(
      <MessageTimelineBlock timeline={timeline} isDark={false} contentClassName="ai-message-content" />,
    );

    const toggle = screen.getByTestId('assistant-steps-toggle');
    expect(toggle.textContent).toContain(STEPS_HIDE);
    fireEvent.click(toggle);

    expect(screen.queryByTestId('assistant-step-thinking')).toBeNull();
    expect(screen.queryByTestId('assistant-step-tool')).toBeNull();
    expect(container.textContent).toContain('最终回答在这里');
    expect(screen.getByTestId('assistant-steps-toggle').textContent).toContain(STEPS_SHOW);
  });
});
