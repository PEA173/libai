// @vitest-environment jsdom
/**
 * 作品级会话存储（创作 AI 面板的会话层落点：IndexedDB 的 chat_sessions_<novelId>）。
 *
 * 钉住三件会静默丢历史的事：
 * 1. 旧版只有一条线性 chat_history_ —— 读出来必须变成一条会话，且**读不回写**；
 * 2. 写会话时同步镜像一份到旧键 —— 回退代码或别的读方不会看到空历史；
 * 3. 超过上限只裁会话条数，不裁掉唯一一条会话里的消息（除 MAX_HISTORY_SIZE 之外）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const store = new Map<string, string>();

vi.mock('../../utils/indexedDb', () => ({
  STORES: { CHAT_HISTORY: 'chat_history' },
  dbGet: vi.fn(async (_s: string, key: string) => store.get(key) ?? null),
  dbSet: vi.fn(async (_s: string, key: string, value: string) => { store.set(key, value); }),
  dbDelete: vi.fn(async (_s: string, key: string) => { store.delete(key); }),
  dbGetAll: vi.fn(async () => []),
}));

import {
  loadNovelChatSessions,
  saveNovelChatSessions,
  newNovelSession,
  loadNovelChatHistory,
  saveNovelChatHistory,
  MAX_NOVEL_CHAT_SESSIONS,
  LEGACY_NOVEL_SESSION_ID,
  type ChatHistoryMessage,
  type NovelChatSession,
} from '../useChatHistoryStore';

function msg(i: number, role: 'user' | 'assistant' = 'user'): ChatHistoryMessage {
  return { id: `m${i}`, role, content: `第 ${i} 条消息`, timestamp: `2026-09-${String((i % 28) + 1).padStart(2, '0')}T00:00:00.000Z` };
}

beforeEach(() => {
  store.clear();
});

describe('作品级会话', () => {
  it('旧线性历史读成一条会话，并且不写回任何键', async () => {
    await saveNovelChatHistory('n1', [msg(1), msg(2, 'assistant')]);
    const before = [...store.keys()];
    const { sessions, activeId } = await loadNovelChatSessions('n1');
    expect(sessions).toHaveLength(1);
    expect(activeId).toBe(LEGACY_NOVEL_SESSION_ID);
    expect(sessions[0].title).toBe('第 1 条消息');
    expect([...store.keys()]).toEqual(before);
  });

  it('写会话会同步镜像当前会话到旧键', async () => {
    const s: NovelChatSession = { ...newNovelSession(), title: '甲', messages: [msg(1)], updated_at: '2026-09-20T00:00:00.000Z' };
    await saveNovelChatSessions('n2', [s]);
    expect(await loadNovelChatHistory('n2')).toEqual(s.messages);
  });

  it('超过上限只留最近的那些，且镜像跟着最新一条', async () => {
    const many = Array.from({ length: MAX_NOVEL_CHAT_SESSIONS + 5 }, (_, i) => ({
      ...newNovelSession(),
      title: `会话 ${i}`,
      messages: [msg(i)],
      updated_at: `2026-01-01T00:00:${String(i % 60).padStart(2, '0')}Z`,
    }));
    await saveNovelChatSessions('n3', many);
    const { sessions } = await loadNovelChatSessions('n3');
    expect(sessions).toHaveLength(MAX_NOVEL_CHAT_SESSIONS);
    const mirrored = await loadNovelChatHistory('n3');
    expect(mirrored).toEqual(sessions[0].messages);
  });

  it('脏数据（形状不对的条目）不会让整份列表读不出来', async () => {
    store.set('chat_sessions_n4', JSON.stringify([{ id: 'ok', title: '好', messages: [msg(1)], created_at: '', updated_at: '' }, { nope: 1 }, null]));
    const { sessions } = await loadNovelChatSessions('n4');
    expect(sessions.map((s) => s.id)).toEqual(['ok']);
  });

  it('没有会话时是空态，不伪造一条', async () => {
    expect(await loadNovelChatSessions('n5')).toEqual({ sessions: [], activeId: null });
  });
});
