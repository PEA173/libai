/**
 * 聊天归档 API 客户端
 *
 * 仅保留 Local-First 归档通道（.novel_assistant/novels/{novel_id}/chats/）。
 * 旧版会话 CRUD（/chat/sessions*）、/chat/send 与 EventSource 流（createChatStream）
 * 无生产消费者，已删除（2026-10-02）；会话真相在前端各面板自己的存储
 * （localStorage / IndexedDB / 项目 payload），归档只是落盘备份，不能续聊。
 */
import client from './client';
import type { ApiResponse } from '../types/api';

export const chatApi = {
  /** 会话落盘：将完整上下文写入书籍专属文件夹（JSON + Markdown 双写） */
  flushSession: (data: {
    session_id: string;
    novel_id?: string | null;
    title?: string;
    model?: string;
    messages: Array<{ role: string; content: string; [key: string]: unknown }>;
  }) =>
    client.post<any, ApiResponse<{ session_id: string; archived: boolean }>>('/chat/sessions/flush', data),

  /** 列出某书的全部归档会话（读 index.json） */
  listArchivedSessions: (novelId?: string | null) =>
    client.get<any, ApiResponse<ArchivedSessionMeta[]>>('/chat/archive/list', {
      params: { novel_id: novelId ?? undefined },
    }),

  /** 载入任一历史归档会话的完整上下文（重构历史窗口） */
  loadArchivedSession: (sessionId: string, novelId?: string | null) =>
    client.get<any, ApiResponse<ArchivedSessionFull>>(`/chat/archive/${sessionId}`, {
      params: { novel_id: novelId ?? undefined },
    }),

  /** 删除归档会话（JSON + MD + index 条目） */
  deleteArchivedSession: (sessionId: string, novelId?: string | null) =>
    client.delete<any, ApiResponse<{ session_id: string; deleted_files: string[] }>>(`/chat/archive/${sessionId}`, {
      params: { novel_id: novelId ?? undefined },
    }),
};

/** 归档会话索引元数据（index.json 条目） */
export interface ArchivedSessionMeta {
  session_id: string;
  title: string;
  model: string;
  message_count: number;
  updated_at: string;
  created_at?: string;
}

/** 归档会话完整上下文（chat_{session_id}.json） */
export interface ArchivedSessionFull extends ArchivedSessionMeta {
  novel_id?: string | null;
  messages: Array<{ role: string; content: string; [key: string]: unknown }>;
}
