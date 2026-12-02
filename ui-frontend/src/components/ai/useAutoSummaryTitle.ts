/**
 * useAutoSummaryTitle —— 自动生成「对话摘要标题」的调度器（T-349）
 *
 * 触发时机（用户只要求"自动、不打扰"，细则在这里定死）：
 *  1. 第一轮回答成功结束后生成一次（此时没有标题）；
 *  2. 之后每新增 SUMMARY_REFRESH_EVERY(=4) 条消息再刷新一次；
 *  3. 用户手动重命名过的会话不再自动覆盖（判定在 sessionTitle.shouldGenerateSummaryTitle）。
 *
 * 三条"不打扰"的硬约束：
 *  · 流式进行中不生成（拿半截回答当素材会起出偏题标题，且会在下一轮再刷新一次）；
 *  · 失败/超时什么都不做 —— 列表继续显示首条消息截断，不报错、不弹窗、不占位；
 *  · 同一 (会话, 消息数) 只发一次请求（不会因为 state 反复更新而打满模型）。
 *
 * 生成函数默认走 api/ai.generateChatSummaryTitle，可注入（测试与离线环境用桩）。
 */
import { useEffect, useRef } from 'react';
import { generateChatSummaryTitle } from '@/api/ai';
import {
  countableMessages,
  normalizeSummaryTitle,
  shouldGenerateSummaryTitle,
  type SummarizableMessage,
} from './sessionTitle';

export type SummaryTitleGenerator = (
  messages: Array<{ role: string; content: string }>,
) => Promise<{ success: boolean; title: string }>;

export interface UseAutoSummaryTitleParams {
  sessionId: string | null;
  /** 当前窗口里的消息（可能还没写进会话记录，以它为准） */
  messages: SummarizableMessage[];
  /** 会话记录上的摘要字段（决定"这一次要不要生成"） */
  session: {
    summaryTitle?: string;
    summaryMessageCount?: number;
    titleManual?: boolean;
  } | null;
  /** 是否正在流式输出 */
  streaming: boolean;
  generate?: SummaryTitleGenerator;
  onGenerated: (patch: {
    sessionId: string;
    title: string;
    messageCount: number;
    at: string;
  }) => void;
}

export function useAutoSummaryTitle({
  sessionId,
  messages,
  session,
  streaming,
  generate = generateChatSummaryTitle,
  onGenerated,
}: UseAutoSummaryTitleParams): void {
  // 已发出的判定键：sessionId:消息数 —— 同一个组合不重复请求
  const attemptRef = useRef<string | null>(null);
  // 回调走 ref：调用方每次渲染都会给新函数，不该因此重新触发一次生成
  const onGeneratedRef = useRef(onGenerated);
  onGeneratedRef.current = onGenerated;

  useEffect(() => {
    if (!sessionId || streaming || !session) return;
    const candidate = {
      messages,
      summaryTitle: session.summaryTitle,
      summaryMessageCount: session.summaryMessageCount,
      titleManual: session.titleManual,
    };
    if (!shouldGenerateSummaryTitle(candidate)) return;

    const messageCount = countableMessages(messages);
    const attemptKey = `${sessionId}:${messageCount}`;
    if (attemptRef.current === attemptKey) return;
    attemptRef.current = attemptKey;

    const material = messages
      .filter((m) => (m.role === 'user' || m.role === 'assistant') && (m.content || '').trim() !== '')
      .map((m) => ({ role: m.role as string, content: m.content as string }));

    void (async () => {
      let result: { success: boolean; title: string } = { success: false, title: '' };
      try {
        result = await generate(material);
      } catch (e: any) {
        // 失败即回落首条消息截断：不弹窗、不占位，只留一行日志给排查用
        console.warn('[AIAssistant] 会话摘要标题生成失败（保持首条消息标题）:', e?.message);
      }
      if (!result?.success) return;
      const title = normalizeSummaryTitle(result.title);
      if (!title) return;
      onGeneratedRef.current({
        sessionId,
        title,
        messageCount,
        at: new Date().toISOString(),
      });
    })();
  }, [sessionId, messages, session, streaming, generate]);
}
