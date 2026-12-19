/**
 * GlobalAgentActionHost.tsx — 全局 Agent 操作确认宿主组件
 *
 * 挂载在 App.tsx 顶层 <AntdApp> 上下文内，订阅 'agent-confirm-action' 自定义事件。
 * 当全局 AI、孵化 AI、创作 AI 或任意 Agent 决策触发写操作/终端指令时：
 * 弹出居中 AgentActionConfirmModal 审查弹窗，支持参数差异审查、作品批量清理复选与终端指令安全核验。
 *
 * 批2：请求改 FIFO 队列——一轮内两个 tool_confirm 先后到达时逐张处理，
 * 不再单槽覆盖把第一张吞掉（步骤行重开仍是兜底，不是主路径）。
 */
import React, { useState, useEffect, useCallback } from 'react';
import { AgentActionConfirmModal, type AgentActionRequest } from './AgentActionConfirmModal';

export const GlobalAgentActionHost: React.FC = () => {
  const [queue, setQueue] = useState<AgentActionRequest[]>([]);

  useEffect(() => {
    const handleConfirm = (e: Event) => {
      try {
        const ce = e as CustomEvent;
        if (ce.detail && ce.detail.tool) {
          const req: AgentActionRequest = {
            tool: ce.detail.tool,
            arguments: ce.detail.arguments || {},
            novels: ce.detail.novels,
            proposalToken: ce.detail.proposalToken || ce.detail.confirm_token,
            proposalIds: ce.detail.proposalIds,
            title: ce.detail.title,
            description: ce.detail.description,
            cardId: ce.detail.cardId || ce.detail.card_id,
            capability: ce.detail.capability,
            capabilityLabel: ce.detail.capabilityLabel || ce.detail.capability_label,
          };
          setQueue((prev) => {
            // 同一张 confirm 卡重复派发（流内+步骤行重开）只排一次
            if (req.cardId && prev.some((r) => r.cardId === req.cardId)) return prev;
            return [...prev, req];
          });
        }
      } catch (err) {
        console.error('[GlobalAgentActionHost] 解析确认请求异常:', err);
      }
    };

    window.addEventListener('agent-confirm-action', handleConfirm);
    return () => {
      window.removeEventListener('agent-confirm-action', handleConfirm);
    };
  }, []);

  const advance = useCallback(() => {
    setQueue((prev) => prev.slice(1));
  }, []);

  const current = queue[0] ?? null;
  return (
    <AgentActionConfirmModal
      key={current ? (current.cardId || `${current.tool}-${queue.length}`) : 'none'}
      open={!!current}
      request={current}
      onClose={advance}
      onConfirm={() => {}}
      onReject={() => {}}
    />
  );
};

export default GlobalAgentActionHost;
