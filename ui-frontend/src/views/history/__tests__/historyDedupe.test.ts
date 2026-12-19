// @vitest-environment jsdom
/**
 * 批2D 历史三路去重：同一段对话在会话库/内核只读/localStorage 三处各存一份，
 * 按首条用户消息指纹认亲只留一条，优先能继续写的、消息更多的。
 */
import { describe, it, expect } from 'vitest';
import { dedupeHistorySessions, sessionFingerprint } from '../HistoryConsole';
import type { HistorySession } from '../../../api/assistantHub';

function sess(partial: Partial<HistorySession>): HistorySession {
  return {
    id: 'x', title: 't', model: '', mode: '', messageCount: 2,
    createdAt: '', updatedAt: '', source: 'local', readOnly: false,
    fingerprint: '第一句问题', ...partial,
  } as HistorySession;
}

describe('sessionFingerprint', () => {
  it('与后端同口径：压空白、截 120 字', () => {
    expect(sessionFingerprint('  你好\n  世界  ')).toBe('你好 世界');
    expect(sessionFingerprint('')).toBe('');
    expect(sessionFingerprint('字'.repeat(500))).toHaveLength(120);
  });
});

describe('dedupeHistorySessions', () => {
  it('三路同一段只留一条，优先可写且消息更多', () => {
    const kernel = sess({ id: 'kernel:abc', source: 'kernel', readOnly: true, messageCount: 10 });
    const hub = sess({ id: 'as_1', messageCount: 4 });
    const local = sess({ id: 'local-chat:u1', messageCount: 6 });
    const { sessions, merged } = dedupeHistorySessions([kernel, hub, local]);
    expect(merged).toBe(2);
    expect(sessions).toHaveLength(1);
    expect(sessions[0].id).toBe('local-chat:u1');
  });

  it('指纹为空不参与去重（宁可重复不误删）', () => {
    const a = sess({ id: 'a', fingerprint: '' });
    const b = sess({ id: 'b', fingerprint: '' });
    const { sessions, merged } = dedupeHistorySessions([a, b]);
    expect(merged).toBe(0);
    expect(sessions).toHaveLength(2);
  });

  it('不同指纹互不影响', () => {
    const a = sess({ id: 'a', fingerprint: '问题一' });
    const b = sess({ id: 'b', fingerprint: '问题二' });
    expect(dedupeHistorySessions([a, b]).sessions).toHaveLength(2);
  });
});
