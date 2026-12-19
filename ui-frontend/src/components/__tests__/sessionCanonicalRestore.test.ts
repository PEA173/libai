/**
 * 批4 P1-3：刷新恢复——流式中断归一 interrupted，正文/步骤保留；
 * 已完成消息不动。
 */
import { describe, expect, it } from 'vitest';
import {
  normalizeInterruptedSessions,
  type ChatSession,
} from '../GlobalAIAssistant.types';

function session(messages: ChatSession['messages']): ChatSession {
  return {
    id: 's1', title: '熔炼', messages,
    createdAt: '2026-01-01', updatedAt: '2026-01-01',
  };
}

describe('normalizeInterruptedSessions', () => {
  it('streaming/tool-running 归一 interrupted 并保留正文与步骤', () => {
    const { sessions, changed } = normalizeInterruptedSessions([
      session([
        { id: 'u1', role: 'user', content: '开始', timestamp: 't' },
        {
          id: 'a1', role: 'assistant', content: '方向判断已写一半',
          timestamp: 't', status: 'streaming', thinking: '思考中',
          timeline: [{ kind: 'tool', label: '读源书' } as never],
        },
        {
          id: 'a2', role: 'assistant', content: '旧回复',
          timestamp: 't', status: 'done',
        },
      ]),
    ]);
    expect(changed).toBe(1);
    const msg = sessions[0].messages[1];
    expect(msg.status).toBe('interrupted');
    expect(msg.interrupted).toBe(true);
    expect(msg.content).toBe('方向判断已写一半');
    expect(msg.thinking).toBe('思考中');
    expect(msg.timeline).toHaveLength(1);
    expect(msg.failureReason).toContain('生成中断');
    expect(sessions[0].messages[2].status).toBe('done');
  });

  it('无中断消息时 changed=0', () => {
    const { changed } = normalizeInterruptedSessions([
      session([{ id: 'a1', role: 'assistant', content: '好', timestamp: 't', status: 'done' }]),
    ]);
    expect(changed).toBe(0);
  });
});
