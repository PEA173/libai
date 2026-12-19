/**
 * 历史对话 / 助手模式 API 客户端。
 *
 * 后端：backend/app/api/assistant_hub.py（/api/assistant-hub/*）。
 * 这里显式做 snake_case ↔ camelCase 映射（client.ts 的拦截器只解包信封，不做键名转换），
 * 界面层因此只看到 camelCase，后端字段改名时只影响本文件。
 */
import client from './client';

export type MessageRole = 'user' | 'assistant' | 'system';

export interface HistoryMessage {
  seq: number;
  role: MessageRole;
  content: string;
  createdAt: string;
}

export interface HistorySession {
  id: string;
  title: string;
  model: string;
  mode: string;
  messageCount: number;
  createdAt: string;
  updatedAt: string;
  /** local = 本软件自己的会话库；kernel = 只读导入的既有会话记录 */
  source: 'local' | 'kernel';
  readOnly: boolean;
  /** 三路去重指纹：首条用户消息归一化（后端 session_fingerprint 同口径） */
  fingerprint?: string;
  messages?: HistoryMessage[];
}

export interface HistoryStorage {
  dbPath: string;
  dataDir: string;
  sessionsTable: string;
  kernelRoot: string;
  kernelRootExists: boolean;
}

export interface HistorySessionList {
  sessions: HistorySession[];
  counts: { local: number; kernel: number; total: number };
  storage: HistoryStorage;
}

export interface AssistantMode {
  id: string;
  name: string;
  description: string;
  toolScope: string;
  /** 该模式的工具数量（后端按允许清单现算，前端不存数字） */
  toolCount: number;
  available: boolean;
  selected: boolean;
  chatDefaults: Record<string, unknown>;
}

export interface AssistantModeState {
  modes: AssistantMode[];
  current: string;
  storage: HistoryStorage;
}

interface Envelope<T> {
  code: number;
  message: string;
  data: T;
}

/** 统一失败文案：中性、不暴露内部原因 */
const FAIL_TEXT = '请稍后再试';

function fail(): never {
  throw new Error(FAIL_TEXT);
}

function unwrap<T>(resp: unknown): T {
  const payload = resp && typeof resp === 'object' && 'data' in resp ? (resp as { data: unknown }).data : resp;
  if (!payload) fail();
  return payload as T;
}

function mapMessage(raw: unknown): HistoryMessage {
  const r = (raw || {}) as Record<string, unknown>;
  const role = r.role;
  return {
    seq: Number(r.seq ?? 0),
    role: (role === 'assistant' || role === 'system' ? role : 'user') as MessageRole,
    content: String(r.content ?? ''),
    createdAt: String(r.created_at ?? r.createdAt ?? ''),
  };
}

function mapSession(raw: unknown): HistorySession {
  const r = (raw || {}) as Record<string, unknown>;
  const source: 'local' | 'kernel' = r.source === 'kernel' ? 'kernel' : 'local';
  return {
    id: String(r.id ?? ''),
    title: String(r.title ?? ''),
    model: String(r.model ?? ''),
    mode: String(r.mode ?? ''),
    messageCount: Number(r.message_count ?? r.messageCount ?? 0),
    createdAt: String(r.created_at ?? r.createdAt ?? ''),
    updatedAt: String(r.updated_at ?? r.updatedAt ?? ''),
    source,
    readOnly: Boolean(r.read_only ?? r.readOnly ?? source === 'kernel'),
    fingerprint: String(r.fingerprint ?? ''),
    messages: Array.isArray(r.messages) ? r.messages.map(mapMessage) : undefined,
  };
}

function mapStorage(raw: unknown): HistoryStorage {
  const r = (raw || {}) as Record<string, unknown>;
  return {
    dbPath: String(r.db_path ?? r.dbPath ?? ''),
    dataDir: String(r.data_dir ?? r.dataDir ?? ''),
    sessionsTable: String(r.sessions_table ?? r.sessionsTable ?? ''),
    kernelRoot: String(r.kernel_root ?? r.kernelRoot ?? ''),
    kernelRootExists: Boolean(r.kernel_root_exists ?? r.kernelRootExists ?? false),
  };
}

function mapMode(raw: unknown): AssistantMode {
  const r = (raw || {}) as Record<string, unknown>;
  return {
    id: String(r.id ?? ''),
    name: String(r.name ?? ''),
    description: String(r.description ?? ''),
    toolScope: String(r.tool_scope ?? r.toolScope ?? ''),
    toolCount: Number(r.tool_count ?? r.toolCount ?? 0),
    available: Boolean(r.available ?? false),
    selected: Boolean(r.selected ?? false),
    chatDefaults: (r.chat_defaults ?? r.chatDefaults ?? {}) as Record<string, unknown>,
  };
}

function mapModeState(raw: unknown): AssistantModeState {
  const r = (raw || {}) as Record<string, unknown>;
  const modes = Array.isArray(r.modes) ? r.modes.map(mapMode) : [];
  return { modes, current: String(r.current ?? ''), storage: mapStorage(r.storage) };
}

const enc = (id: string) => encodeURIComponent(id);

export const assistantHubApi = {
  /** 会话列表（自带库 + 只读导入），query 命中标题或消息内容 */
  listSessions: async (params: { query?: string; limit?: number; includeKernel?: boolean } = {}) => {
    const resp = await client.get<Envelope<Record<string, unknown>>>('/assistant-hub/sessions', {
      params: {
        query: params.query ?? '',
        limit: params.limit ?? 200,
        include_kernel: params.includeKernel ?? true,
      },
    });
    const data = unwrap<Record<string, unknown>>(resp);
    const counts = (data.counts || {}) as Record<string, unknown>;
    return {
      sessions: Array.isArray(data.sessions) ? data.sessions.map(mapSession) : [],
      counts: {
        local: Number(counts.local ?? 0),
        kernel: Number(counts.kernel ?? 0),
        total: Number(counts.total ?? 0),
      },
      storage: mapStorage(data.storage),
    } as HistorySessionList;
  },

  /** 打开某条会话（消息按顺序回填） */
  openSession: async (sessionId: string) => {
    const resp = await client.get<Envelope<Record<string, unknown>>>('/assistant-hub/sessions/' + enc(sessionId));
    const data = unwrap<Record<string, unknown>>(resp);
    if (!data.session) fail();
    return { session: mapSession(data.session), storage: mapStorage(data.storage) };
  },

  /** 新建一条对话（模式取当前选中的模式） */
  createSession: async (params: { title?: string; model?: string; mode?: string } = {}) => {
    const resp = await client.post<Envelope<Record<string, unknown>>>('/assistant-hub/sessions', {
      title: params.title ?? '',
      model: params.model ?? '',
      mode: params.mode ?? '',
    });
    const data = unwrap<Record<string, unknown>>(resp);
    if (!data.session) fail();
    return mapSession(data.session);
  },

  /** 继续对话：旧会话回填进新会话，旧会话原样不动。mode 空则由服务端取当前模式 */
  continueSession: async (sessionId: string, mode = '') => {
    const resp = await client.post<Envelope<Record<string, unknown>>>(
      '/assistant-hub/sessions/' + enc(sessionId) + '/continue',
      { mode },
    );
    const data = unwrap<Record<string, unknown>>(resp);
    if (!data.session) fail();
    return mapSession(data.session);
  },

  /** 往会话里追加一条消息（只写本软件的会话库） */
  appendMessage: async (sessionId: string, role: MessageRole, content: string) => {
    const resp = await client.post<Envelope<Record<string, unknown>>>(
      '/assistant-hub/sessions/' + enc(sessionId) + '/messages',
      { role, content },
    );
    const data = unwrap<Record<string, unknown>>(resp);
    if (!data.session) fail();
    return mapSession(data.session);
  },

  renameSession: async (sessionId: string, title: string) => {
    const resp = await client.patch<Envelope<Record<string, unknown>>>(
      '/assistant-hub/sessions/' + enc(sessionId),
      { title },
    );
    const data = unwrap<Record<string, unknown>>(resp);
    if (!data.session) fail();
    return mapSession(data.session);
  },

  deleteSession: async (sessionId: string) => {
    await client.delete<Envelope<Record<string, unknown>>>('/assistant-hub/sessions/' + enc(sessionId));
    return sessionId;
  },

  clearSessions: async () => {
    const resp = await client.delete<Envelope<Record<string, unknown>>>('/assistant-hub/sessions');
    const data = unwrap<Record<string, unknown>>(resp);
    return {
      removed: Number(data.removed ?? 0),
      canonicalRemoved: Number(data.canonical_removed ?? 0),
      kernelRemaining: Number(data.kernel_remaining ?? 0),
    };
  },

  listModes: async () => {
    const resp = await client.get<Envelope<Record<string, unknown>>>('/assistant-hub/modes');
    return mapModeState(unwrap<Record<string, unknown>>(resp));
  },
};

export default assistantHubApi;
