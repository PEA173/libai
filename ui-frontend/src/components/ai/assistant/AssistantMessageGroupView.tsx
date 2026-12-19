import React from 'react';
import { Spin, message as antdMessage } from 'antd';
import type { Message } from '@/components/GlobalAIAssistant.types';
import { computeProposalMetrics } from '@/components/GlobalAIAssistant.types';
import { renderMessageContent } from '@/components/GlobalAIAssistant.components';
import { GroupChatConsensusCard } from '@/components/ai/GroupChatConsensusCard';
import { AssistantFailureNotice } from '@/components/ai/AssistantFailureNotice';

export interface AssistantMessageGroupViewProps {
  msg: Message;
  isStreaming: boolean;
  groupRounds: number;
  isDark: boolean;
  textSecondary: string;
  onGroupSingleRetry: (msgId: string, resp: any) => void;
  onDeleteMessage: (msgId: string) => void;
  onAdoptProposal: (prop: {
    modelId: string;
    modelName: string;
    roleTitle: string;
    fullContent: string;
    proposalSummary: string;
  }) => void;
}

export const AssistantMessageGroupView: React.FC<AssistantMessageGroupViewProps> = ({
  msg,
  isStreaming,
  groupRounds,
  isDark,
  textSecondary,
  onGroupSingleRetry,
  onDeleteMessage,
  onAdoptProposal,
}) => {
  return (
    <div className="ai-message-body" style={{ width: '100%' }}>
      {msg.status === 'error' && (
        <AssistantFailureNotice
          reason={msg.failureReason || '群聊这一轮没有完成'}
          kind={msg.failureReasonKind || msg.errorKind}
          suggestion={msg.failureNextStep}
          detail={msg.failureDetail}
          raw={msg.failureRaw}
          attempts={msg.failureAttempts}
          isDark={isDark}
        />
      )}
      {(
        <div className="ai-group-timeline">
          {msg.groupResponses && msg.groupResponses.length > 0 ? (
            msg.groupResponses.map((resp, rIdx) => (
              <div
                key={rIdx}
                className="ai-group-card"
                style={{
                  borderLeft: `3px solid ${
                    resp.role_color === 'red'
                      ? 'var(--ds-error)'
                      : resp.role_color === 'green'
                      ? 'var(--ds-success)'
                      : resp.role_color === 'orange'
                      ? 'var(--ds-warning)'
                      : 'var(--ds-info)'
                  }`,
                  marginLeft: 0,
                  marginBottom: 8,
                  padding: '8px 12px',
                  borderRadius: '0 8px 8px 0',
                  background: 'var(--ds-surface-hover)',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4, flexWrap: 'wrap' }}>
                  <span style={{ fontSize: 12, fontWeight: 700, color: 'var(--ds-info)' }}>
                    {resp.role_color === 'red' ? '🔴' : resp.role_color === 'green' ? '🟢' : resp.role_color === 'orange' ? '🟡' : '🔵'}{' '}
                    {resp.role_label}
                  </span>
                  <span style={{ fontSize: 12, fontWeight: 600 }}>{resp.model_name}</span>
                  <span style={{ fontSize: 10, color: textSecondary }}>
                    第{resp.round}轮 {resp.latency_ms ? `· ${resp.latency_ms}ms` : ''}
                  </span>
                  {resp.status === 'error' && (
                    <span style={{ fontSize: 10, color: 'var(--ds-error)', fontWeight: 600 }}>⚠️ 失败</span>
                  )}
                  {resp.truncated && (
                    <span style={{ fontSize: 9, color: 'var(--ds-warning)', fontWeight: 600 }} title="发言超过500字已截断">
                      ✂️ 已截断
                    </span>
                  )}
                  {resp.duplicate_warning && (
                    <span
                      style={{ fontSize: 9, color: 'var(--ds-warning)', fontWeight: 600 }}
                      title={`观点与 ${resp.duplicate_warning} 高度重复`}
                    >
                      ⚠️ 与{resp.duplicate_warning}重复
                    </span>
                  )}
                  {resp.is_agent_initiated && (
                    <span
                      style={{ fontSize: 9, color: 'var(--ds-accent)', fontWeight: 600 }}
                      title="主动性引擎触发：AI 检测到冷场后主动发起新话题"
                    >
                      💡 新话题
                    </span>
                  )}
                  {/* 单模型重试 */}
                  {resp.status === 'error' && !isStreaming && (
                    <button
                      className="ai-msg-action-btn"
                      title="单独重试"
                      onClick={() => onGroupSingleRetry(msg.id, resp)}
                      style={{ opacity: 1, width: 18, height: 18 }}
                    >
                      <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                        <polyline points="23 4 23 10 17 10" />
                        <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10" />
                      </svg>
                    </button>
                  )}
                </div>
                <div className="ai-message-content" style={{ fontSize: 13, lineHeight: 1.7 }}>
                  {resp.status === 'error' ? (
                    <span style={{ color: 'var(--ds-error)' }}>❌ {resp.error_msg || resp.content || '调用失败'}</span>
                  ) : resp.fragments && resp.fragments.length > 1 ? (
                    resp.fragments.map((frag: string, fIdx: number) => (
                      <div
                        key={fIdx}
                        style={{
                          marginBottom: fIdx < (resp.fragments?.length ?? 1) - 1 ? 6 : 0,
                          padding: '4px 8px',
                          background: 'var(--ds-surface-hover)',
                          borderRadius: 6,
                        }}
                      >
                        {renderMessageContent(frag)}
                      </div>
                    ))
                  ) : (
                    renderMessageContent(resp.content)
                  )}
                </div>
                {/* 单条复制 */}
                {resp.status !== 'error' && (
                  <button
                    className="ai-msg-action-btn"
                    title="复制此条"
                    onClick={() => {
                      navigator.clipboard.writeText(resp.content);
                      antdMessage.success('已复制');
                    }}
                    style={{ marginTop: 4, opacity: 0.5 }}
                  >
                    <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                      <rect x="9" y="9" width="13" height="13" rx="2" ry="2" />
                      <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                    </svg>
                  </button>
                )}
              </div>
            ))
          ) : (
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '12px 0' }}>
              <Spin size="small" />
              <span style={{ fontSize: 12, color: textSecondary }}>
                {msg.groupModels?.length || 0} 个模型正在接力讨论中...
              </span>
            </div>
          )}
          {/* 流式中提示 */}
          {msg.status === 'streaming' && msg.groupResponses && msg.groupResponses.length > 0 && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '4px 0', fontSize: 11, color: textSecondary }}>
              <Spin size="small" style={{ transform: 'scale(0.7)' }} />
              讨论进行中...
            </div>
          )}

          {/* 现代 Agent 多模型群聊共识与决选投票卡片 */}
          {msg.groupResponses && msg.groupResponses.length > 0 && msg.status !== 'streaming' && (() => {
            const proposals = msg.groupResponses.map((r, i) => {
              const metric = computeProposalMetrics(r, msg.groupResponses || []);
              return {
                modelId: r.model_id || `resp-${i}`,
                modelName: r.model_name || 'AI 模型',
                roleTitle: r.role_label || (i === 0 ? '剧情架构师' : i === 1 ? '文笔修辞主编' : '读者爽点代表'),
                roleColor:
                  r.role_color === 'red'
                    ? 'var(--ds-error)'
                    : r.role_color === 'green'
                    ? 'var(--ds-success)'
                    : r.role_color === 'orange'
                    ? 'var(--ds-warning)'
                    : 'var(--ds-accent)',
                avatarIcon: i === 0 ? '🏛️' : i === 1 ? '✍️' : '🎯',
                proposalSummary: r.content ? (r.content.length > 120 ? r.content.slice(0, 120) + '...' : r.content) : '无详细方案',
                fullContent: r.content || '',
                supportRate: metric.score,
                keyAdvantage: metric.advantage,
              };
            });
            const sortedProposals = [...proposals].sort((a, b) => b.supportRate - a.supportRate);
            const topModel = sortedProposals[0];
            const modelsText = proposals.map((p) => p.modelName).filter(Boolean).join('、');
            const dynamicConclusion = `共 ${proposals.length} 个方案（${modelsText}）。参考分按篇幅、关键词覆盖、重复/截断粗算，不是评审结论；分最高的是【${topModel?.roleTitle || '首选方案'}】，请读原文自行判断。`;

            return (
              <GroupChatConsensusCard
                topic={msg.content || '多模型接力协作研讨'}
                roundCount={groupRounds || 2}
                activeRound={groupRounds || 2}
                isDark={isDark}
                proposals={proposals}
                consensusConclusion={dynamicConclusion}
                recommendedModelId={topModel?.modelId || proposals[0]?.modelId || 'resp-0'}
                onAdoptProposal={(prop) => {
                  onAdoptProposal({
                    modelId: prop.modelId,
                    modelName: prop.modelName,
                    roleTitle: prop.roleTitle,
                    fullContent: prop.fullContent || '',
                    proposalSummary: prop.proposalSummary,
                  });
                }}
              />
            );
          })()}
        </div>
      )}
      <div className="ai-message-footer">
        <span className="ai-message-time">
          {new Date(msg.timestamp).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}
        </span>
        {/* 群聊消息操作 */}
        {!isStreaming && (
          <div className="ai-message-actions">
            <button
              className="ai-msg-action-btn ai-msg-action-danger"
              title="删除"
              onClick={() => onDeleteMessage(msg.id)}
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <polyline points="3 6 5 6 21 6" />
                <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
              </svg>
            </button>
          </div>
        )}
      </div>
    </div>
  );
};
