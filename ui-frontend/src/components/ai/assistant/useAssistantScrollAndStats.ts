import React, { useState, useCallback, useMemo } from 'react';
import type { Message } from '../../GlobalAIAssistant.types';
import { stripContextPrefix } from './assistantUtils';

export interface UseAssistantScrollAndStatsProps {
  messages: Message[];
  messagesContainerRef: React.RefObject<HTMLDivElement | null>;
  messagesEndRef: React.RefObject<HTMLDivElement | null>;
  userHasScrolledUpRef: React.MutableRefObject<boolean>;
}

export function useAssistantScrollAndStats({
  messages,
  messagesContainerRef,
  messagesEndRef,
  userHasScrolledUpRef,
}: UseAssistantScrollAndStatsProps) {
  const [showScrollBtn, setShowScrollBtn] = useState(false);
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);
  const [hoveredTurnId, setHoveredTurnId] = useState<string | null>(null);
  const [sessionLoading, setSessionLoading] = useState(false);

  /* ---------- 对话记录轮次节点提取 (对标 Trae 左侧节点导航轨) ---------- */
  const conversationTurns = useMemo(() => {
    const list: Array<{
      id: string;
      turnNumber: number;
      prompt: string;
      fullPrompt: string;
      timestamp?: string;
    }> = [];
    let count = 0;
    messages.forEach((m) => {
      if (m.role === 'user' && m.content) {
        count++;
        const cleanPrompt = stripContextPrefix(m.content).trim();
        const preview = cleanPrompt.length > 22 ? cleanPrompt.slice(0, 22) + '...' : cleanPrompt;
        list.push({
          id: m.id,
          turnNumber: count,
          prompt: preview || `第 ${count} 轮对话`,
          fullPrompt: cleanPrompt,
          timestamp: m.timestamp,
        });
      }
    });
    return list;
  }, [messages]);

  const jumpToTurn = useCallback((turnId: string) => {
    const el = document.getElementById(`msg-${turnId}`);
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      setActiveTurnId(turnId);
    }
  }, []);

  const handleMessagesScroll = useCallback(() => {
    const el = messagesContainerRef.current;
    if (!el) return;
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const isAtBottom = distFromBottom < 120;
    userHasScrolledUpRef.current = !isAtBottom;
    setShowScrollBtn(distFromBottom > 120);

    if (conversationTurns.length > 0) {
      const containerTop = el.getBoundingClientRect().top;
      let currentVisible = conversationTurns[0].id;
      for (const turn of conversationTurns) {
        const msgEl = document.getElementById(`msg-${turn.id}`);
        if (msgEl) {
          const rect = msgEl.getBoundingClientRect();
          if (rect.top - containerTop <= 160) {
            currentVisible = turn.id;
          }
        }
      }
      setActiveTurnId(currentVisible);
    }
  }, [conversationTurns, messagesContainerRef, userHasScrolledUpRef]);

  const scrollToBottom = useCallback(() => {
    userHasScrolledUpRef.current = false;
    setShowScrollBtn(false);
    const el = messagesContainerRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
    } else {
      messagesEndRef.current?.scrollIntoView({ behavior: 'auto' });
    }
  }, [messagesContainerRef, messagesEndRef, userHasScrolledUpRef]);

  // 会话级累计统计
  const sessionStats = useMemo(() => {
    let totalMs = 0;
    let toolMs = 0;
    let llmCalls = 0;
    let completionTokens = 0;
    for (const m of messages) {
      if (m.role !== 'assistant') continue;
      if (typeof m.durationMs === 'number' && m.durationMs > 0) totalMs += m.durationMs;
      if (m.usage?.llmCalls) llmCalls += m.usage.llmCalls;
      if (m.usage?.completionTokens) completionTokens += m.usage.completionTokens;
      for (const t of m.toolCalls || []) {
        if (typeof t.duration_ms === 'number' && t.duration_ms > 0) toolMs += t.duration_ms;
      }
    }
    const ttfts: number[] = [];
    for (const m of messages) {
      const v = m.usage?.ttftMs;
      if (typeof v === 'number' && v >= 0) ttfts.push(v);
    }
    return {
      modelMs: Math.max(0, totalMs - toolMs),
      toolMs,
      llmCalls,
      completionTokens,
      avgTtftMs: ttfts.length > 0 ? Math.round(ttfts.reduce((a, b) => a + b, 0) / ttfts.length) : undefined,
    };
  }, [messages]);

  // 最近一条成功回答的真实 usage
  const latestAssistantUsage = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      const m = messages[i];
      if (m.role !== 'assistant') continue;
      if (m.status === 'error' || m.status === 'streaming' || m.status === 'tool-running') return undefined;
      if (m.usage) return m.usage;
    }
    return undefined;
  }, [messages]);

  return {
    showScrollBtn,
    setShowScrollBtn,
    activeTurnId,
    setActiveTurnId,
    hoveredTurnId,
    setHoveredTurnId,
    sessionLoading,
    setSessionLoading,
    conversationTurns,
    jumpToTurn,
    handleMessagesScroll,
    scrollToBottom,
    sessionStats,
    latestAssistantUsage,
  };
}
