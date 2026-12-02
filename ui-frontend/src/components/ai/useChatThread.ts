/**
 * T-217 useChatThread —— 三个入口共用的一段对话落库逻辑
 *
 * 职责只有两件：
 *  1. 进入入口时恢复该范围（scope + 项目 + 章节 + 阶段）最近一条线程的历史消息；
 *  2. 把这次新产生的消息追加进同一条线程（msg_key 幂等，重复渲染不会重复写）。
 *
 * 落库失败一律降级为「本次不持久化」，绝不阻断对话本身。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import chatThreads, { chatRangeKey } from '../../api/chatThreads';
import type { ChatThread, ChatThreadMessage, ChatThreadTarget } from '../../api/chatThreads';

export interface ChatTurnInput {
  role: 'user' | 'assistant' | 'system';
  content: string;
  /** 组件内的稳定消息键（同一条消息多次触发只会写一行） */
  key: string;
  model?: string;
  /** 轮次事实（耗时 / 失败类别 / 收尾状态），随消息一起落库到 chat_messages.meta */
  meta?: Record<string, unknown>;
}

export interface UseChatThreadOptions {
  /** 恢复到的历史消息（只在这次进入入口时给一次） */
  onRestore?: (messages: ChatThreadMessage[], thread: ChatThread | null) => void;
  /** 关掉恢复（只要写不要读的场景） */
  restore?: boolean;
}

export interface UseChatThreadResult {
  threadId: number | null;
  ready: boolean;
  persist: (turn: ChatTurnInput) => Promise<boolean>;
  persistMany: (turns: ChatTurnInput[]) => Promise<void>;
  reload: () => Promise<void>;
}

export function useChatThread(
  target: ChatThreadTarget | null,
  options: UseChatThreadOptions = {},
): UseChatThreadResult {
  const rangeKey = target ? chatRangeKey(target) : '';
  const targetRef = useRef<ChatThreadTarget | null>(target);
  targetRef.current = target;
  const optionsRef = useRef(options);
  optionsRef.current = options;

  const threadIdRef = useRef<number | null>(null);
  const persistedRef = useRef<Set<string>>(new Set());
  const [threadId, setThreadId] = useState<number | null>(null);
  const [ready, setReady] = useState(false);
  const [reloadTick, setReloadTick] = useState(0);

  const doResume = useCallback(async (key: string) => {
    const current = targetRef.current;
    if (!current || !key) return;
    persistedRef.current = new Set();
    threadIdRef.current = null;
    try {
      const data = await chatThreads.resume(current, 200, false);
      const thread = data?.thread ?? null;
      if (thread) {
        threadIdRef.current = thread.id;
        setThreadId(thread.id);
      }
      const messages = Array.isArray(data?.messages) ? data.messages : [];
      // 恢复回来的行已在库里：把它们登记成「已持久化」，避免渲染后又被写一遍
      for (const m of messages) persistedRef.current.add(key + '::' + String(m.id));
      if (messages.length > 0) optionsRef.current.onRestore?.(messages, thread);
    } catch (e) {
      console.warn('[useChatThread] 历史对话恢复失败（本次以空对话继续）:', e);
    }
  }, []);

  const hasTarget = target !== null && target !== undefined && rangeKey !== '';

  useEffect(() => {
    if (!hasTarget) {
      setReady(true);
      return;
    }
    if (optionsRef.current.restore === false) {
      setReady(true);
      return;
    }
    let cancelled = false;
    setReady(false);
    void doResume(rangeKey).finally(() => {
      if (!cancelled) setReady(true);
    });
    return () => {
      cancelled = true;
    };
    // 范围一变就换线程
  }, [rangeKey, hasTarget, reloadTick, doResume]);

  const persist = useCallback(
    async (turn: ChatTurnInput): Promise<boolean> => {
      const current = targetRef.current;
      if (!current || !rangeKey || !turn) return false;
      const content = typeof turn.content === 'string' ? turn.content : '';
      if (!content.trim()) return false;
      const msgKey = rangeKey + '::' + turn.key;
      if (persistedRef.current.has(msgKey)) return false;
      persistedRef.current.add(msgKey);
      try {
        let id = threadIdRef.current;
        if (!id) {
          const thread = await chatThreads.ensureThread(current);
          if (!thread) throw new Error('线程创建失败');
          id = thread.id;
          threadIdRef.current = id;
          setThreadId(id);
        }
        await chatThreads.appendMessage(id, {
          role: turn.role,
          content,
          model: turn.model,
          msgKey,
          meta: turn.meta,
        });
        return true;
      } catch (e) {
        persistedRef.current.delete(msgKey); // 允许下次渲染重试
        console.warn('[useChatThread] 对话落库失败（本次降级为不持久化）:', e);
        return false;
      }
    },
    [rangeKey],
  );

  const persistMany = useCallback(
    async (turns: ChatTurnInput[]) => {
      const list = Array.isArray(turns) ? turns : [];
      for (const turn of list) {
        await persist(turn);
      }
    },
    [persist],
  );

  const reload = useCallback(async () => {
    setReloadTick((n) => n + 1);
  }, []);

  return useMemo(
    () => ({ threadId, ready, persist, persistMany, reload }),
    [threadId, ready, persist, persistMany, reload],
  );
}

/** 给面板用：把库里的线程消息转成组件内的消息形状 */
export function threadMessageRole(role: string): 'user' | 'assistant' {
  return role === 'user' ? 'user' : 'assistant';
}

export default useChatThread;
