import { describe, expect, it } from 'vitest';
import {
  reassignIncubationSessions,
  type ChatSession,
} from '../GlobalAIAssistant.types';

function sess(partial: Partial<ChatSession>): ChatSession {
  return {
    id: 's1',
    title: '对话',
    messages: [],
    createdAt: '2026-12-18T00:00:00.000Z',
    updatedAt: '2026-12-18T00:00:00.000Z',
    ...partial,
  };
}

describe('reassignIncubationSessions（转化继承会话改挂）', () => {
  it('同项目会话改挂作品分区：移动非复制，保留 projectId 溯源与 id', () => {
    const sessions = [
      sess({ id: 'a', scope: 'incubation', projectId: 'p1', targetTitle: '旧项目' }),
      sess({ id: 'b', scope: 'incubation', projectId: 'p2' }),
      sess({ id: 'c', scope: 'global' }),
    ];
    const { sessions: next, moved } = reassignIncubationSessions(sessions, 'p1', '42', '新书');
    expect(moved.map((s) => s.id)).toEqual(['a']);
    expect(next).toHaveLength(3);
    const a = next.find((s) => s.id === 'a')!;
    expect(a.scope).toBe('editor');
    expect(a.novelId).toBe('42');
    expect(a.projectId).toBe('p1');
    expect(a.targetTitle).toBe('新书');
    expect(next.find((s) => s.id === 'b')!.scope).toBe('incubation');
    expect(next.find((s) => s.id === 'c')!.scope).toBe('global');
  });

  it('幂等：重复跑不重复改挂，已挂别的作品不抢', () => {
    const sessions = [
      sess({ id: 'a', scope: 'editor', projectId: 'p1', novelId: '42' }),
      sess({ id: 'b', scope: 'editor', projectId: 'p1', novelId: '99' }),
    ];
    const { moved } = reassignIncubationSessions(sessions, 'p1', '42');
    expect(moved).toEqual([]);
  });

  it('无 scope 老数据按 projectId 改挂', () => {
    const { moved } = reassignIncubationSessions(
      [sess({ id: 'a', projectId: 'p1' })], 'p1', '42');
    expect(moved).toHaveLength(1);
    expect(moved[0].scope).toBe('editor');
  });
});
