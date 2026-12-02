import React, { useState } from 'react';
import { Tag, Button, Space, message as antdMessage } from 'antd';
import {
  TrophyFilled,
  TeamOutlined,
  CheckCircleFilled,
  FireOutlined,
  StarFilled,
  MailOutlined,
} from '@ant-design/icons';
import { createInspiration } from '../../api/inspirationBox';

export interface ModelProposal {
  modelId: string;
  modelName: string;
  roleTitle: string; // e.g. '剧情架构师', '人设心理专家', '文笔修辞主编', '读者爽点代表'
  roleColor: string;
  avatarIcon?: string;
  proposalSummary: string;
  supportRate: number; // e.g. 88%
  keyAdvantage: string;
  fullContent?: string;
}

export interface GroupChatConsensusCardProps {
  topic: string;
  roundCount: number;
  activeRound: number;
  proposals: ModelProposal[];
  consensusConclusion: string;
  recommendedModelId: string;
  isDark?: boolean;
  onAdoptProposal: (proposal: ModelProposal) => void;
}

/**
 * 现代 Agent 多模型群聊议事与共识决选卡片 (Group Chat Consensus & Voting Matrix)
 * 对标 WorkBuddy Colleague Teams / Antigravity 多智能体协同：
 * 将平铺串行输出升格为具备角色人格、交锋回合流转与结构化共识决选的专家圆桌。
 */
export const GroupChatConsensusCard: React.FC<GroupChatConsensusCardProps> = ({
  topic,
  roundCount,
  activeRound,
  proposals,
  consensusConclusion,
  recommendedModelId,
  isDark: _isDark = false,
  onAdoptProposal,
}) => {
  const [selectedProposalId, setSelectedProposalId] = useState<string>(recommendedModelId || proposals[0]?.modelId || '');
  const [savingInspiration, setSavingInspiration] = useState(false);

  const winningProposal = proposals.find((p) => p.modelId === selectedProposalId) || proposals[0];

  const handleSaveToInspiration = async () => {
    if (!winningProposal) return;
    setSavingInspiration(true);
    try {
      await createInspiration({
        title: `AI圆桌共识：${topic.slice(0, 30)}`,
        source_type: 'ai_generated',
        user_note: `【${winningProposal.roleTitle} (${winningProposal.modelName})】共识契合度 ${winningProposal.supportRate}%\n亮点：${winningProposal.keyAdvantage}`,
        evidence: [
          {
            raw_text: `${winningProposal.fullContent || winningProposal.proposalSummary}\n\n总编裁定最佳共识：\n${consensusConclusion}`,
          },
        ],
      });
      antdMessage.success('🎉 已将本轮圆桌方案成功存入灵感暂存箱！');
    } catch {
      navigator.clipboard.writeText(winningProposal.proposalSummary);
      antdMessage.info('方案正文已复制到剪贴板，可手动粘贴');
    } finally {
      setSavingInspiration(false);
    }
  };

  return (
    <div
      style={{
        margin: '12px 0',
        borderRadius: 10,
        border: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)',
        overflow: 'hidden',
        boxShadow: 'var(--ds-shadow-sm)',
      }}
    >
      {/* 头部议事状态与回合指示 */}
      <div
        style={{
          padding: '10px 14px',
          background: 'var(--ds-surface-hover)',
          borderBottom: '1px solid var(--ds-border)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 6,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              width: 22,
              height: 22,
              borderRadius: 6,
              background: 'var(--ds-accent)',
              color: 'var(--ds-text-inverse)',
              fontSize: 12,
            }}
          >
            <TeamOutlined />
          </span>
          <span style={{ fontWeight: 700, fontSize: 13, color: 'var(--ds-text-primary)' }}>
            多模型圆桌决选 · 终审共识矩阵
          </span>
          <Tag color="purple" style={{ fontSize: 10, padding: '0 6px', borderRadius: 4, margin: 0 }}>
            Round {activeRound} / {roundCount}
          </Tag>
        </div>

        <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
          共参与：{proposals.length} 位专业智能体模型
        </div>
      </div>

      {/* 议题与总编共识摘要 */}
      <div style={{ padding: '12px 14px' }}>
        <div
          style={{
            fontSize: 12,
            color: 'var(--ds-text-secondary)',
            lineHeight: 1.6,
            marginBottom: 10,
          }}
        >
          <strong style={{ color: 'var(--ds-accent)' }}>圆桌议题：</strong> {topic}
        </div>

        {/* 终审共识高亮框 */}
        <div
          style={{
            padding: '10px 12px',
            borderRadius: 8,
            background: 'var(--ds-surface-selected)',
            border: '1px solid var(--ds-success)',
            marginBottom: 12,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
            <TrophyFilled style={{ color: 'var(--ds-success)', fontSize: 14 }} />
            <strong style={{ fontSize: 12, color: 'var(--ds-success)' }}>总编裁定最佳共识：</strong>
          </div>
          <div style={{ fontSize: 12, color: 'var(--ds-text-primary)', lineHeight: 1.6 }}>
            {consensusConclusion || '经过多轮交锋，各模型在核心主线冲突推进上达成高度共识，推荐采纳平衡剧情爽点与人物逻辑的方案。'}
          </div>
        </div>

        {/* 各模型方案对比矩阵 */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 12 }}>
          {proposals.map((proposal) => {
            const isSelected = selectedProposalId === proposal.modelId;
            const isRecommended = proposal.modelId === recommendedModelId;

            return (
              <div
                key={proposal.modelId}
                onClick={() => setSelectedProposalId(proposal.modelId)}
                style={{
                  padding: '10px 12px',
                  borderRadius: 8,
                  border: isSelected ? '1px solid var(--ds-accent)' : '1px solid var(--ds-border)',
                  background: isSelected ? 'var(--ds-surface-selected)' : 'var(--ds-surface)',
                  cursor: 'pointer',
                  transition: 'all 0.15s ease',
                  position: 'relative',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <Tag
                      style={{
                        background: 'var(--ds-surface-hover)',
                        borderColor: 'var(--ds-border)',
                        color: 'var(--ds-text-primary)',
                        fontWeight: 600,
                        fontSize: 10,
                        padding: '0 6px',
                        margin: 0,
                      }}
                    >
                      {proposal.roleTitle}
                    </Tag>
                    <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                      {proposal.modelName}
                    </span>
                    {isRecommended && (
                      <Tag color="gold" style={{ fontSize: 9, padding: '0 4px', margin: 0 }}>
                        <StarFilled /> 主席团力荐
                      </Tag>
                    )}
                  </div>

                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                      综合评估分 (提案排序)
                    </span>
                    <strong style={{ fontSize: 12, color: 'var(--ds-success)' }}>{proposal.supportRate} 分</strong>
                  </div>
                </div>

                <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: 1.5 }}>
                  {proposal.proposalSummary}
                </div>

                <div
                  style={{
                    fontSize: 11,
                    color: 'var(--ds-text-tertiary)',
                    marginTop: 4,
                    display: 'flex',
                    alignItems: 'center',
                    gap: 4,
                  }}
                >
                  <FireOutlined style={{ color: 'var(--ds-warning)', fontSize: 11 }} />
                  <span>核心亮点：{proposal.keyAdvantage}</span>
                </div>
              </div>
            );
          })}
        </div>

        {/* 底部采纳动作 */}
        {winningProposal && (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              paddingTop: 10,
              borderTop: '1px solid var(--ds-border)',
            }}
          >
            <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
              当前选定方案：<strong>{winningProposal.roleTitle}</strong> ({winningProposal.modelName})
            </div>

            <Space>
              <Button
                size="middle"
                icon={<MailOutlined />}
                loading={savingInspiration}
                onClick={handleSaveToInspiration}
                style={{ fontSize: 12, borderRadius: 6 }}
              >
                存入灵感箱
              </Button>
              <Button
                type="primary"
                size="middle"
                icon={<CheckCircleFilled />}
                onClick={() => {
                  onAdoptProposal(winningProposal);
                  antdMessage.success(`已成功采纳「${winningProposal.roleTitle}」的方案，正合流至创作大纲！`);
                }}
                style={{
                  background: 'var(--ds-accent)',
                  borderRadius: 6,
                  fontSize: 12,
                  fontWeight: 600,
                  boxShadow: 'var(--ds-shadow-sm)',
                }}
              >
                一键采纳此方案并写入设定
              </Button>
            </Space>
          </div>
        )}
      </div>
    </div>
  );
};
