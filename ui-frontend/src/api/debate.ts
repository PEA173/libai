// ui-frontend/src/api/debate.ts
// 内阁辩论统一 API 客户端

import client from './client';

export interface DebateStartResult {
  success: boolean;
  debate_id?: number;
  error?: string;
}

export interface DebateStepResult {
  success: boolean;
  agent_name?: string;
  content?: string;
  status?: string;
  error?: string;
}

export interface DebateMessage {
  id: number;
  agent_name: string;
  color: string;
  content: string;
  round_number: number;
  created_at: string;
  is_oracle?: boolean;
}

export interface DebateHistoryResult {
  success: boolean;
  topic?: string;
  status?: string;
  messages: DebateMessage[];
  error?: string;
}

export interface DebateHistoryFull extends DebateHistoryResult {
  active_round?: number;
  silenced_agents?: string[];
  snapshot?: { provider: string; model_id: string; model_name: string };
  is_oracle?: number;
}

export const debateApi = {
  /**
   * 启动一场新的内阁辩论（V1 快照）
   * 注意：client 响应拦截器已返回 body 本体，此处禁止再 .data 解包
   */
  start: (novelId: number | string, topic: string, options?: { chapter_content?: string }): Promise<DebateStartResult & { snapshot?: { provider: string; model_id: string; model_name: string } }> =>
    client.post('/creative/swarm/debate/start', { novel_id: Number(novelId), topic, ...(options?.chapter_content ? { chapter_content: options.chapter_content } : {}) }),

  /**
   * 单步推进辩论（一位议员发言）非流式
   */
  step: (debateId: number, novelId: number | string, userOracle?: string): Promise<DebateStepResult & { error_type?: string; retryable?: boolean }> =>
    client.post(`/creative/swarm/debate/${debateId}/step`, {
      novel_id: Number(novelId),
      user_oracle: userOracle,
    }),

  /**
   * 流式单步推进 SSE
   * 事件: status | agent_started | chunk | agent_completed | error | complete
   */
  stepStream: (
    debateId: number,
    novelId: number | string,
    callbacks: {
      onAgentStarted?: (agent: string, color: string) => void;
      onChunk?: (chunk: string) => void;
      onAgentCompleted?: (data: { agent_name: string; content: string; color: string }) => void;
      onError?: (error: string, error_type?: string) => void;
      onComplete?: (status: string) => void;
      onStatus?: (phase: string, msg: string) => void;
    },
    userOracle?: string,
    signal?: AbortSignal,
  ): AbortController => {
    const controller = new AbortController();
    if (signal) {
      if (signal.aborted) controller.abort();
      else signal.addEventListener('abort', () => controller.abort(), { once: true });
    }
    (async () => {
      try {
        const resp = await fetch(`/api/creative/swarm/debate/${debateId}/step/stream`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ novel_id: Number(novelId), ...(userOracle ? { user_oracle: userOracle } : {}) }),
          signal: controller.signal,
        });
        if (!resp.ok) {
          callbacks.onError?.(`HTTP ${resp.status}`, 'NETWORK');
          return;
        }
        const reader = resp.body?.getReader();
        if (!reader) { callbacks.onError?.('无法读取流', 'UNKNOWN'); return; }
        const decoder = new TextDecoder();
        let buffer = '';
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split('\n');
          buffer = lines.pop() || '';
          for (const line of lines) {
            const t = line.trim();
            if (!t.startsWith('data: ')) continue;
            try {
              const ev = JSON.parse(t.slice(6));
              if (ev.type === 'agent_started') callbacks.onAgentStarted?.(ev.agent_name, ev.color);
              else if (ev.type === 'chunk') callbacks.onChunk?.(ev.content || '');
              else if (ev.type === 'agent_completed') callbacks.onAgentCompleted?.(ev);
              else if (ev.type === 'error') callbacks.onError?.(ev.error || '失败', ev.error_type);
              else if (ev.type === 'complete') callbacks.onComplete?.(ev.status);
              else if (ev.type === 'status') callbacks.onStatus?.(ev.phase, ev.message);
            } catch { /* ignore */ }
          }
        }
      } catch (e: any) {
        if (e?.name === 'AbortError') callbacks.onError?.('已取消', 'CANCELLED');
        else callbacks.onError?.(e?.message || '流式失败', 'UNKNOWN');
      }
    })();
    return controller;
  },

  /**
   * 注入最高神谕（扭转辩论方向）
   */
  intervene: (debateId: number, novelId: number | string, oracle: string): Promise<DebateStepResult> =>
    client.post(`/creative/swarm/debate/${debateId}/intervene`, {
      novel_id: Number(novelId),
      oracle,
    }),

  /**
   * 更新议员禁言列表
   */
  mute: (debateId: number, silencedList: string[]): Promise<{ success: boolean }> =>
    client.post(`/creative/swarm/debate/${debateId}/mute`, {
      silenced_list: silencedList,
    }),

  /**
   * 获取辩论历史消息（V1 含 is_oracle + snapshot）
   */
  history: (debateId: number): Promise<DebateHistoryFull> =>
    client.get(`/creative/swarm/debate/${debateId}/history`),
};
