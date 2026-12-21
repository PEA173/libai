// @vitest-environment jsdom
/**
 * 回归：/ai/chat/answer、/ai/chat/steer、/ai/chat/fork 的
 * 响应信封解包。client 拦截器返回的已是 { code, message, data }，负载在 resp.data；
 * 旧写法 `resp?.data ?? resp` 再取 body.code 恒为 undefined ⇒ 永远返回 false，
 * 导致点击提问卡片后虽然后端已把答案写进内核，前端仍把答案当新消息「补充回答」
 * 排进队列，等当前轮结束后再重复发送一次。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const hoisted = vi.hoisted(() => ({ post: vi.fn() }));

vi.mock('../client', () => ({
  default: { get: vi.fn(), post: hoisted.post },
  aiClient: { post: vi.fn() },
  unwrapData: (resp: any) => resp?.data ?? resp,
}));

import { answerChatQuestion, answerChatQuestionDetailed, forkChatSession, steerChat } from '../ai';

beforeEach(() => {
  hoisted.post.mockReset();
});

describe('聊天控制接口信封解包', () => {
  it('answerChatQuestion：{code:0,data:{answered:true}} ⇒ true（不再触发补充回答排队）', async () => {
    hoisted.post.mockResolvedValue({ code: 0, message: 'success', data: { answered: true } });
    await expect(answerChatQuestion('chat-1', 'q-1', [{ id: 'a', selected: ['x'] }])).resolves.toBe(true);
    expect(hoisted.post.mock.calls[0][0]).toBe('/ai/chat/answer');
  });

  it('answerChatQuestion：后端说提问已结束 ⇒ false（保留新消息兜底）', async () => {
    hoisted.post.mockResolvedValue({ code: 1, message: '这个提问已经结束或不存在', data: { answered: false } });
    await expect(answerChatQuestion('chat-1', 'q-1', [{ id: 'a', selected: ['x'] }])).resolves.toBe(false);
  });

  it('answerChatQuestionDetailed：已结束 ⇒ ended（取消可收卡），没送到 ⇒ failed（卡保留）', async () => {
    hoisted.post.mockResolvedValue({ code: 1, message: '这个提问已经结束或不存在', data: { answered: false } });
    await expect(answerChatQuestionDetailed('chat-1', 'q-1', [])).resolves.toBe('ended');
    hoisted.post.mockRejectedValue(new Error('network down'));
    await expect(answerChatQuestionDetailed('chat-1', 'q-1', [])).resolves.toBe('failed');
    hoisted.post.mockResolvedValue({ code: 0, message: 'success', data: { answered: true } });
    await expect(answerChatQuestionDetailed('chat-1', 'q-1', [])).resolves.toBe('answered');
  });

  it('steerChat：{code:0,data:{steered:true}} ⇒ true', async () => {
    hoisted.post.mockResolvedValue({ code: 0, message: 'success', data: { steered: true } });
    await expect(steerChat('chat-1', '改一下方向')).resolves.toBe(true);
  });

  it('forkChatSession：成功读取 data.session_id，不再恒抛「分叉失败」', async () => {
    hoisted.post.mockResolvedValue({
      code: 0,
      message: 'success',
      data: {
        session_id: 'fork-1',
        parent_session_id: 'chat-1',
        fork_turn: 3,
        kernel_fork: false,
        session: { title: '分支', messages: [{ role: 'user', content: '你好' }] },
      },
    });
    const result = await forkChatSession({
      sessionId: 'chat-1',
      turnSeq: 3,
      messages: [{ role: 'user', content: '你好' }],
    });
    expect(result.sessionId).toBe('fork-1');
    expect(result.parentSessionId).toBe('chat-1');
    expect(result.messages).toEqual([{ role: 'user', content: '你好' }]);
  });
});
