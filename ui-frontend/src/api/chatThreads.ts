/**
 * T-217 统一对话线程 API 客户端
 *
 * 三个入口（全局 AI 助手 / 孵化 AI / 创作面板）共用同一套端点，
 * 批4 P1-3：会话单一真源是 chat_sessions + chat_messages；
 * chat_threads 是范围镜像，localStorage 是前端缓存。
 *
 * 注：responseInterceptor 已把响应解包成 {code, message, data}，
 * 所以这里用 unwrapData 取负载，不要写 resp.data.data。
 */
import client, { unwrapData } from './client';

export type ChatScope = 'global' | 'incubation' | 'editor';

export interface ChatThreadTarget {
  scope: ChatScope;
  projectId?: string | number | null;
  chapterId?: string | number | null;
  stage?: string | null;
}

export interface ChatThread {
  id: number;
  threadKey: string;
  rangeKey: string;
  scope: ChatScope;
  projectId: string;
  chapterId: string;
  stage: string;
  title: string;
  titleLocked: boolean;
  legacySessionId: number | null;
  createdAt: string;
  updatedAt: string;
  archived: boolean;
}

export interface ChatThreadMessage {
  id: number;
  threadId: number;
  role: string;
  content: string;
  model: string;
  tokens: number;
  createdAt: string;
  supersededBy: number | null;
  msgKey: string | null;
  meta: string | null;
}

export interface ChatThreadSearchHit {
  messageId: number;
  role: string;
  snippet: string;
  createdAt: string;
  threadId: number;
  threadTitle: string;
  scope: ChatScope;
  projectId: string;
  chapterId: string;
  stage: string;
}

/** 范围键：与后端 build_chat_range_key 同口径（测试与去重都用它） */
export function chatRangeKey(target: ChatThreadTarget): string {
  const part = (v: string | number | null | undefined) =>
    v === null || v === undefined ? '' : String(v).trim();
  return [
    part(target.scope),
    part(target.projectId),
    part(target.chapterId),
    part(target.stage),
  ].join('|');
}

function params(target: ChatThreadTarget) {
  return {
    scope: target.scope,
    project_id: target.projectId != null ? String(target.projectId) : undefined,
    chapter_id: target.chapterId != null ? String(target.chapterId) : undefined,
    stage: target.stage != null ? String(target.stage) : undefined,
  };
}

export const chatThreads = {
  /** 取（或建）该范围的在线线程 */
  ensureThread: async (target: ChatThreadTarget): Promise<ChatThread | undefined> => {
    const resp = await client.post<any, any>('/chat/threads', {
      ...params(target),
      title: undefined,
    });
    return unwrapData<ChatThread>(resp);
  },

  /** 进入入口时恢复该范围最近一条线程 + 历史消息 */
  resume: async (
    target: ChatThreadTarget,
    limit = 200,
    create = true,
  ): Promise<{ thread: ChatThread | null; messages: ChatThreadMessage[] } | undefined> => {
    const resp = await client.get<any, any>('/chat/threads/resume', {
      params: { ...params(target), limit, create },
    });
    return unwrapData<{ thread: ChatThread | null; messages: ChatThreadMessage[] }>(resp);
  },

  listThreads: async (
    target?: Partial<ChatThreadTarget> & { includeArchived?: boolean; limit?: number },
  ): Promise<ChatThread[]> => {
    const resp = await client.get<any, any>('/chat/threads', {
      params: {
        scope: target?.scope,
        project_id: target?.projectId != null ? String(target.projectId) : undefined,
        chapter_id: target?.chapterId != null ? String(target.chapterId) : undefined,
        stage: target?.stage != null ? String(target.stage) : undefined,
        include_archived: target?.includeArchived ? true : undefined,
        limit: target?.limit,
      },
    });
    const data = unwrapData<ChatThread[]>(resp);
    return Array.isArray(data) ? data : [];
  },

  listMessages: async (
    threadId: number,
    options: { limit?: number; includeSuperseded?: boolean } = {},
  ): Promise<ChatThreadMessage[]> => {
    const resp = await client.get<any, any>('/chat/threads/' + threadId + '/messages', {
      params: {
        limit: options.limit,
        include_superseded: options.includeSuperseded === false ? false : undefined,
      },
    });
    const data = unwrapData<{ messages: ChatThreadMessage[] }>(resp);
    return Array.isArray(data?.messages) ? data!.messages : [];
  },

  /** 追加一条消息（msg_key 幂等：同键重复写只落一行） */
  appendMessage: async (
    threadId: number,
    body: {
      role: 'user' | 'assistant' | 'system';
      content: string;
      model?: string;
      msgKey?: string;
      supersedes?: number;
      /** 轮次事实（耗时 / 失败类别 / 收尾状态），落库到 chat_messages.meta */
      meta?: Record<string, unknown>;
    },
  ): Promise<{ id: number; created: boolean } | undefined> => {
    const resp = await client.post<any, any>('/chat/threads/' + threadId + '/messages', {
      role: body.role,
      content: body.content,
      model: body.model,
      msg_key: body.msgKey,
      supersedes: body.supersedes,
      meta: body.meta ? JSON.stringify(body.meta) : undefined,
    });
    return unwrapData<{ message: { id: number; created: boolean } }>(resp)?.message;
  },

  /** 用户改名（锁住标题，后续自动标题不再覆盖） */
  renameThread: async (threadId: number, title: string): Promise<ChatThread | undefined> => {
    const resp = await client.post<any, any>('/chat/threads/' + threadId + '/rename', { title });
    return unwrapData<ChatThread>(resp);
  },

  /** 自动标题（只在用户没改过名时生效） */
  autoTitle: async (threadId: number, title: string): Promise<boolean> => {
    const resp = await client.post<any, any>('/chat/threads/' + threadId + '/auto-title', { title });
    return Boolean(unwrapData<{ applied: boolean }>(resp)?.applied);
  },

  /** 按完整 msg_key 删除共享线程中的指定消息，禁止宽前缀误删其他会话 */
  deleteMessagesByKeys: async (threadId: number, msgKeys: string[]): Promise<number> => {
    const keys = Array.from(new Set((msgKeys || []).filter((k) => typeof k === 'string' && k)));
    if (keys.length === 0) return 0;
    const resp = await client.post<any, any>(
      '/chat/threads/' + threadId + '/messages/delete-by-keys',
      { msg_keys: keys },
    );
    return Number(unwrapData<{ deleted: number }>(resp)?.deleted || 0);
  },

  /** 软删线程（archived=1，数据库行保留） */
  deleteThread: async (threadId: number): Promise<boolean> => {
    const resp = await client.delete<any, any>('/chat/threads/' + threadId);
    return Boolean(unwrapData<{ archived: boolean }>(resp)?.archived);
  },

  /** 关键词搜历史消息（含命中片段与所属线程） */
  /** 批4 P1-3：整份会话幂等同步进真源 chat_sessions（含结构化 meta） */
  syncCanonical: async (session: unknown, messages: unknown[]): Promise<boolean> => {
    try {
      await client.post<any, any>('/chat/canonical/sync', { session, messages });
      return true;
    } catch (e) {
      console.warn('[chatThreads] 真源同步失败（本地缓存仍在）:', e);
      return false;
    }
  },

  /** 批4 P1-3：读真源会话供启动对账合并 */
  listCanonical: async (limit = 50): Promise<any[]> => {
    const resp = await client.get<any, any>('/chat/canonical/sessions', {
      params: { limit },
    });
    const data = unwrapData<any[]>(resp);
    return Array.isArray(data) ? data : [];
  },

  search: async (
    keyword: string,
    options: { scope?: ChatScope; projectId?: string | number | null; limit?: number } = {},
  ): Promise<ChatThreadSearchHit[]> => {
    if (!keyword || !keyword.trim()) return [];
    const resp = await client.get<any, any>('/chat/search', {
      params: {
        q: keyword,
        scope: options.scope,
        project_id: options.projectId != null ? String(options.projectId) : undefined,
        limit: options.limit,
      },
    });
    const data = unwrapData<{ hits: ChatThreadSearchHit[] }>(resp);
    return Array.isArray(data?.hits) ? data!.hits : [];
  },
};

export default chatThreads;
