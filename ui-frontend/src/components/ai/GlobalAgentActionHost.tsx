/**
 * GlobalAgentActionHost.tsx — 全局 Agent 操作确认宿主组件
 *
 * 挂载在 App.tsx 顶层 <AntdApp> 上下文内，订阅 'agent-confirm-action' 自定义事件。
 * 当全局 AI、孵化 AI、创作 AI 或任意 Agent 决策触发写操作/终端指令时：
 * 弹出居中 AgentActionConfirmModal 审查弹窗，支持参数差异审查、作品批量清理复选与终端指令安全核验。
 */
import React, { useState, useEffect } from 'react';
import { AgentActionConfirmModal, type AgentActionRequest } from './AgentActionConfirmModal';

export const GlobalAgentActionHost: React.FC = () => {
  const [request, setRequest] = useState<AgentActionRequest | null>(null);

  useEffect(() => {
    const handleConfirm = (e: Event) => {
      try {
        const ce = e as CustomEvent;
        if (ce.detail && ce.detail.tool) {
          setRequest({
            tool: ce.detail.tool,
            arguments: ce.detail.arguments || {},
            novels: ce.detail.novels,
            proposalToken: ce.detail.proposalToken || ce.detail.confirm_token,
            proposalIds: ce.detail.proposalIds,
            title: ce.detail.title,
            description: ce.detail.description,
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

  return (
    <AgentActionConfirmModal
      open={!!request}
      request={request}
      onClose={() => setRequest(null)}
      onConfirm={() => setRequest(null)}
      onReject={() => setRequest(null)}
    />
  );
};

export default GlobalAgentActionHost;
