/**
 * 聊天历史持久化 Store
 * 管理全局和小说特定的聊天历史（IndexedDB + localStorage 降级）
 */
import { create } from 'zustand';
import { dbGet, dbSet, dbDelete, dbGetAll, STORES } from '../utils/indexedDb';
// 标题派生规则三处面板同源（见 chatSessionModel.ts 的说明）
import { deriveChatTitle } from '../components/ai/chatSessionModel';

export interface ChatHistoryMessage {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  timestamp: string;
  status?: 'sending' | 'streaming' | 'done' | 'error';
}

/* ==================== 常量 ==================== */
const GLOBAL_CHAT_KEY = 'global_chat_history';
const NOVEL_CHAT_PREFIX = 'chat_history_';
const MAX_HISTORY_SIZE = 100;

/* ==================== 内部工具 ==================== */

async function safeGetItem(key: string): Promise<string | null> {
  try {
    const value = await dbGet<any>(STORES.CHAT_HISTORY, key);
    if (value === null || value === undefined) return null;
    return typeof value === 'string' ? value : JSON.stringify(value);
  } catch { return null; }
}

async function safeSetItem(key: string, value: string) {
  try { await dbSet(STORES.CHAT_HISTORY, key, value); } catch (e) { console.warn("[ChatHistory] dbSet failed:", e); }
}

async function safeRemoveItem(key: string) {
  try { await dbDelete(STORES.CHAT_HISTORY, key); } catch (e) { console.warn("[ChatHistory] dbDelete failed:", e); }
}

/* ==================== 全局聊天历史 ==================== */

export async function loadGlobalChatHistory(): Promise<ChatHistoryMessage[]> {
  const raw = await safeGetItem(GLOBAL_CHAT_KEY);
  if (!raw) return [];
  try { const p = JSON.parse(raw); return Array.isArray(p) ? p : []; } catch { return []; }
}

export async function saveGlobalChatHistory(messages: ChatHistoryMessage[]) {
  await safeSetItem(GLOBAL_CHAT_KEY, JSON.stringify(messages.slice(-MAX_HISTORY_SIZE)));
}

export async function clearGlobalChatHistory() {
  await safeRemoveItem(GLOBAL_CHAT_KEY);
}

/* ==================== 小说特定聊天历史 ==================== */

function getNovelChatKey(novelId: string) { return `${NOVEL_CHAT_PREFIX}${novelId}`; }

export async function loadNovelChatHistory(novelId: string): Promise<ChatHistoryMessage[]> {
  if (!novelId) return [];
  const raw = await safeGetItem(getNovelChatKey(novelId));
  if (!raw) return [];
  try { const p = JSON.parse(raw); return Array.isArray(p) ? p : []; } catch { return []; }
}

export async function saveNovelChatHistory(novelId: string, messages: ChatHistoryMessage[]) {
  if (!novelId) return;
  await safeSetItem(getNovelChatKey(novelId), JSON.stringify(messages.slice(-MAX_HISTORY_SIZE)));
}

export async function clearNovelChatHistory(novelId: string) {
  if (!novelId) return;
  await safeRemoveItem(getNovelChatKey(novelId));
}

/* ==================== 作品级多会话（创作 AI 面板的会话层） ==================== */

/**
 * 一条会话。与孵化侧 ai_content[stage].chat_sessions 同形
 * （那边随项目 payload 走、这边按作品存 IndexedDB，但字段一致，
 * 所以 ChatSessionList / chatSessionModel 一份实现两处用）。
 */
export interface NovelChatSession {
  id: string;
  title: string;
  messages: ChatHistoryMessage[];
  created_at: string;
  updated_at: string;
}

/** 每个作品最多留几条会话（与孵化侧同一个数，两处行为要一致） */
export const MAX_NOVEL_CHAT_SESSIONS = 10;

const NOVEL_SESSIONS_PREFIX = 'chat_sessions_';

/** 旧版线性历史迁移出来的那条会话的固定 id（固定才幂等） */
export const LEGACY_NOVEL_SESSION_ID = 'cs_legacy';

function genNovelSessionId(): string {
  return `cs_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

/** 结构防御：读到的可能是旧构建/手改过的脏数据，形状不对就当没有 */
function parseSessions(raw: string | null): NovelChatSession[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (s): s is NovelChatSession =>
        !!s && typeof s.id === 'string' && Array.isArray(s.messages),
    );
  } catch {
    return [];
  }
}

/**
 * 读某作品的会话列表（含旧数据迁移）。
 * 迁移是纯读：旧 chat_history_ 不会因此被改写，读多少次都不落盘。
 */
export async function loadNovelChatSessions(
  novelId: string,
): Promise<{ sessions: NovelChatSession[]; activeId: string | null }> {
  if (!novelId) return { sessions: [], activeId: null };
  const sessions = parseSessions(await safeGetItem(`${NOVEL_SESSIONS_PREFIX}${novelId}`));
  if (sessions.length > 0) {
    const sorted = [...sessions].sort((a, b) => (Date.parse(b.updated_at) || 0) - (Date.parse(a.updated_at) || 0));
    return { sessions, activeId: sorted[0].id };
  }
  const legacy = await loadNovelChatHistory(novelId);
  if (legacy.length === 0) return { sessions: [], activeId: null };
  return {
    sessions: [
      {
        id: LEGACY_NOVEL_SESSION_ID,
        title: deriveChatTitle(legacy),
        messages: legacy,
        created_at: legacy[0]?.timestamp ?? '',
        updated_at: legacy[legacy.length - 1]?.timestamp ?? '',
      },
    ],
    activeId: LEGACY_NOVEL_SESSION_ID,
  };
}

/**
 * 写会话列表。同时把「最近那条会话」镜像回旧键 chat_history_：
 * 只读旧键的一方（以及万一要回退代码的场合）因此不会看到空历史。
 */
export async function saveNovelChatSessions(
  novelId: string,
  sessions: NovelChatSession[],
): Promise<void> {
  if (!novelId) return;
  const trimmed = [...sessions]
    .sort((a, b) => (Date.parse(b.updated_at) || 0) - (Date.parse(a.updated_at) || 0))
    .slice(0, MAX_NOVEL_CHAT_SESSIONS)
    .map((s) => ({ ...s, messages: s.messages.slice(-MAX_HISTORY_SIZE) }));
  await safeSetItem(`${NOVEL_SESSIONS_PREFIX}${novelId}`, JSON.stringify(trimmed));
  const newest = trimmed[0];
  if (newest) {
    await saveNovelChatHistory(novelId, newest.messages);
  }
}

export function newNovelSession(): NovelChatSession {
  const now = new Date().toISOString();
  return { id: genNovelSessionId(), title: '新对话', messages: [], created_at: now, updated_at: now };
}

/** 删掉某作品的全部会话（含旧键镜像） */
export async function clearNovelChatSessions(novelId: string): Promise<void> {
  if (!novelId) return;
  await safeRemoveItem(`${NOVEL_SESSIONS_PREFIX}${novelId}`);
  await clearNovelChatHistory(novelId);
}

/* ==================== 清理过期历史 ==================== */

export async function cleanupOldChatHistory(maxAgeDays: number = 90) {
  const cutoff = Date.now() - maxAgeDays * 24 * 60 * 60 * 1000;
  try {
    const all = await dbGetAll<string>(STORES.CHAT_HISTORY);
    for (const { key, value } of all) {
      if (key === GLOBAL_CHAT_KEY || key.startsWith(NOVEL_CHAT_PREFIX)) {
        try {
          const messages: ChatHistoryMessage[] = JSON.parse(value);
          if (messages.length > 0) {
            const lastTs = new Date(messages[messages.length - 1].timestamp).getTime();
            if (lastTs > 0 && lastTs < cutoff) await safeRemoveItem(key);
          }
        } catch (e) {
          console.warn("[ChatHistory] message parse failed:", e);
        }
      }
    }
  } catch (e) {
    console.warn("[ChatHistory] cleanExpired failed:", e);
  }
}

/* ==================== Zustand Store ==================== */

interface ChatHistoryState {
  globalMessages: ChatHistoryMessage[];
  novelMessages: ChatHistoryMessage[];
  activeNovelId: string | null;
  loadGlobalMessages: () => Promise<void>;
  saveGlobalMessages: (messages: ChatHistoryMessage[]) => Promise<void>;
  clearGlobalMessages: () => Promise<void>;
  loadNovelMessages: (novelId: string) => Promise<void>;
  saveNovelMessages: (novelId: string, messages: ChatHistoryMessage[]) => Promise<void>;
  clearNovelMessages: (novelId: string) => Promise<void>;
  setActiveNovelId: (novelId: string | null) => void;
}

export const useChatHistoryStore = create<ChatHistoryState>((set) => ({
  globalMessages: [],
  novelMessages: [],
  activeNovelId: null,

  loadGlobalMessages: async () => set({ globalMessages: await loadGlobalChatHistory() }),
  saveGlobalMessages: async (m) => { await saveGlobalChatHistory(m); set({ globalMessages: m }); },
  clearGlobalMessages: async () => { await clearGlobalChatHistory(); set({ globalMessages: [] }); },

  loadNovelMessages: async (novelId) => {
    if (!novelId) { set({ novelMessages: [], activeNovelId: null }); return; }
    set({ novelMessages: await loadNovelChatHistory(novelId), activeNovelId: novelId });
  },
  saveNovelMessages: async (novelId, m) => { await saveNovelChatHistory(novelId, m); set({ novelMessages: m }); },
  clearNovelMessages: async (novelId) => { await clearNovelChatHistory(novelId); set({ novelMessages: [] }); },
  setActiveNovelId: (novelId) => set({ activeNovelId: novelId }),
}));
