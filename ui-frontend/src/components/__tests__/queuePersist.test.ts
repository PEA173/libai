import { describe, expect, it, beforeEach } from 'vitest';
import {
  loadPersistedQueues,
  loadPersistedQueueState,
  persistQueues,
  persistQueueState,
} from '../GlobalAIAssistant.queue';

const store = new Map<string, string>();
(globalThis as any).localStorage = {
  getItem: (k: string) => store.get(k) ?? null,
  setItem: (k: string, v: string) => { store.set(k, v); },
  removeItem: (k: string) => { store.delete(k); },
  clear: () => store.clear(),
};

describe('message queue persistence', () => {
  beforeEach(() => store.clear());

  it('round-trips queued items per session', () => {
    persistQueues({
      s1: [{ id: 'mq-1', content: '第一条' }, { id: 'mq-2', content: '第二条' }],
      s2: [{ id: 'mq-3', content: '别的会话' }],
    });
    const loaded = loadPersistedQueues();
    expect(loaded.s1.map((i) => i.content)).toEqual(['第一条', '第二条']);
    expect(loaded.s2).toHaveLength(1);
  });

  it('sending/ephemeral 恢复为待确认，不消失不自动发（批2）', () => {
    persistQueues({
      s1: [
        { id: 'mq-1', content: '发送中', sending: true },
        { id: 'mq-2', content: '排队中', ephemeralContext: '长上下文' },
      ],
    });
    const state = loadPersistedQueueState();
    expect(state.queues.s1).toHaveLength(2);
    expect(state.queues.s1[0].sending).toBeUndefined();
    expect(state.queues.s1[1].ephemeralContext).toBeUndefined();
    expect(state.queues.s1[1].contextLost).toBe(true);
    expect(state.paused.s1).toBe(true);
  });

  it('paused 落盘：停止后刷新不自动开跑（批2）', () => {
    persistQueueState({ s1: [{ id: 'mq-1', content: '停住的' }] }, { s1: true });
    const state = loadPersistedQueueState();
    expect(state.paused.s1).toBe(true);
    expect(state.queues.s1[0].content).toBe('停住的');
  });

  it('v1 裸 queues 形状兼容读', () => {
    localStorage.setItem('lzh:message-queue:v1',
      JSON.stringify({ s1: [{ id: 'mq-1', content: '旧格式' }] }));
    expect(loadPersistedQueues().s1[0].content).toBe('旧格式');
  });

  it('empty queue clears storage, corrupt data loads empty', () => {
    persistQueues({ s1: [{ id: 'mq-1', content: 'x' }] });
    persistQueues({});
    expect(loadPersistedQueues()).toEqual({});
    localStorage.setItem('lzh:message-queue:v1', '{bad json');
    expect(loadPersistedQueues()).toEqual({});
  });
});
