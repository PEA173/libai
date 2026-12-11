// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { AssistantFailureNotice } from '../AssistantFailureNotice';
import { MessageTimelineBlock } from '../chat-renderer';
import { preservePartialAssistantText } from '../failureCopy';

describe('失败提示卡', () => {
  it('展示原因、下一步、具体额度解释，详细错误默认折叠且可展开', () => {
    render(
      <AssistantFailureNotice
        reason="AI 服务暂时不可用"
        kind="upstream_server"
        suggestion="稍后再试；连续出现就换一个模型"
        raw="dsh: RATE_LIMIT: 429 group_daily_usage_limit"
        attempts={[{ model_id: 'glm-5.3', kind: 'rate_limited', reason: 'daily usage limit' }]}
      />,
    );
    const alert = screen.getByTestId('assistant-failure-notice');
    expect(alert.textContent).toContain('原因：AI 服务暂时不可用');
    expect(alert.textContent).toContain('下一步：稍后再试');
    expect(screen.queryByTestId('assistant-failure-raw')).toBeNull();
    fireEvent.click(screen.getByTestId('assistant-failure-raw-toggle'));
    expect(screen.getByTestId('assistant-failure-raw').textContent).toContain('glm-5.3');
    expect(screen.getByTestId('assistant-failure-raw').textContent).toContain('daily usage limit');
  });

  it('时间线只有思考/工具时，fallback 正文仍渲染（失败后不被吞）', async () => {
    render(
      <MessageTimelineBlock
        timeline={[{ kind: 'thinking', text: '先查一下' }]}
        fallbackContent="已经生成的半段回答"
        isDark={false}
        isStreaming={false}
        contentClassName="ai-message-content"
      />,
    );
    expect(await screen.findByText('已经生成的半段回答')).toBeTruthy();
  });

  it('部分正文与失败提示可以同时存在（模拟 finalizeAsError 后的数据）', () => {
    const partial = preservePartialAssistantText({
      content: '已经完成的第一步分析：\n- 作品数据正常',
      timeline: [{ kind: 'text', text: '已经完成的第一步分析' }],
    });
    const { rerender } = render(
      <div>
        <div data-testid="partial-body">{partial}</div>
        <AssistantFailureNotice reason="模型服务这一轮没跑完" kind="resident_error" />
      </div>,
    );
    expect(screen.getByTestId('partial-body').textContent).toContain('作品数据正常');
    expect(screen.getByTestId('assistant-failure-notice').textContent).toContain('模型服务这一轮没跑完');
    rerender(<div />);
    expect(screen.queryByTestId('assistant-failure-notice')).toBeNull();
  });
});
