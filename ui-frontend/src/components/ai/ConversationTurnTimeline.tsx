import React from 'react';
import { DS_Z } from '@/design-system/tokens/layers';

export interface TurnNode {
  id: string;
  turnNumber: number;
  prompt: string;
  fullPrompt: string;
  timestamp?: string;
}

export interface ConversationTurnTimelineProps {
  turns: TurnNode[];
  activeTurnId: string | null;
  hoveredTurnId: string | null;
  onHoverTurn: (turnId: string | null) => void;
  onSelectTurn: (turnId: string) => void;
  isDark: boolean;
}

/**
 * 对话记录轮次节点导航轨 (Item 对标 Trae / Cursor 对话记录节点显示功能)
 * 固定在对话区右侧，以纵向小圆点展示每一轮问答；当前轮次或悬停时向左浮出气泡标签，支持一键点击平滑跳转。
 * 放在右侧而不是左侧：左侧是对话列表展开按钮的落点，导航轨占住左侧会挡住该按钮。
 */
export const ConversationTurnTimeline: React.FC<ConversationTurnTimelineProps> = ({
  turns,
  activeTurnId,
  hoveredTurnId,
  onHoverTurn,
  onSelectTurn,
  isDark: _isDark,
}) => {
  if (!turns || turns.length < 1) return null;

  // 气泡展示规则：仅在鼠标明确悬停在节点圆点上时浮现气泡，未悬停时保持极简圆点轨，绝不常驻遮挡内容
  const effectivePillId = hoveredTurnId;

  return (
    <div
      className="ai-conversation-turn-timeline"
      style={{
        width: 32,
        position: 'relative',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'flex-start',
        padding: '24px 0 16px',
        flexShrink: 0,
        userSelect: 'none',
        zIndex: DS_Z.control,
        /* 点轨内缩：不贴面板右缘/圆角，四周留白成浮轨 */
        margin: '8px 8px 8px 0',
        border: '1px solid var(--ds-border-subtle)',
        borderRadius: 10,
        background: 'var(--ds-surface-subtle)',
      }}
      onMouseLeave={() => onHoverTurn(null)}
    >
      {/* 垂直连接轴导线 */}
      {turns.length > 1 && (
        <div
          style={{
            position: 'absolute',
            top: 36,
            bottom: 36,
            left: '50%',
            width: 1,
            background: 'var(--ds-border-default)',
            transform: 'translateX(-50%)',
            zIndex: DS_Z.base,
          }}
        />
      )}

      {/* 轮次圆点列表 */}
      {turns.map((turn) => {
        const isActive = turn.id === activeTurnId || (!activeTurnId && turn.id === turns[turns.length - 1]?.id);
        const isHovered = turn.id === hoveredTurnId;
        const showPill = turn.id === effectivePillId;

        const dotSize = isActive ? 8 : isHovered ? 8 : 6;
        const dotBg = isActive
          ? 'var(--ds-text-primary)'
          : isHovered
          ? 'var(--ds-text-secondary)'
          : 'var(--ds-text-tertiary)';

        return (
          <div
            key={turn.id}
            style={{
              position: 'relative',
              width: 32,
              height: 28,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              cursor: 'pointer',
              zIndex: showPill ? 50 : 2,
            }}
            onClick={(e) => {
              e.stopPropagation();
              onSelectTurn(turn.id);
            }}
            onMouseEnter={() => onHoverTurn(turn.id)}
            onMouseLeave={() => {
              if (hoveredTurnId === turn.id) {
                onHoverTurn(null);
              }
            }}
            title={`第 ${turn.turnNumber} 轮：${turn.fullPrompt}`}
          >
            {/* 圆点节点 */}
            <div
              style={{
                width: dotSize,
                height: dotSize,
                borderRadius: '50%',
                background: dotBg,
                boxShadow: isActive
                  ? '0 0 0 2px var(--ds-border-strong)'
                  : 'none',
                transition: 'all 0.18s cubic-bezier(0.4, 0, 0.2, 1)',
              }}
            />

            {/* 轮次气泡标签（仿 Trae 纯正深色胶囊气泡） */}
            {showPill && (
              <div
                style={{
                  position: 'absolute',
                  right: 28,
                  top: '50%',
                  transform: 'translateY(-50%)',
                  background: 'var(--ds-surface-overlay)',
                  color: 'var(--ds-text-primary)',
                  padding: '4px 10px',
                  borderRadius: 6,
                  fontSize: 12,
                  lineHeight: '18px',
                  fontWeight: 500,
                  whiteSpace: 'nowrap',
                  maxWidth: 260,
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  boxShadow: 'var(--ds-shadow-floating)',
                  zIndex: DS_Z.panel,
                  pointerEvents: 'none',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  border: '1px solid var(--ds-border)',
                }}
              >
                {/* 气泡左侧小三角指示箭头 */}
                <div
                  style={{
                    position: 'absolute',
                    right: -5,
                    top: '50%',
                    transform: 'translateY(-50%)',
                    width: 0,
                    height: 0,
                    borderTop: '5px solid transparent',
                    borderBottom: '5px solid transparent',
                    borderLeft: '5px solid var(--ds-surface-overlay)',
                  }}
                />
                <span style={{ fontSize: 10, color: 'var(--ds-text-tertiary)', fontWeight: 600, flexShrink: 0 }}>
                  #{turn.turnNumber}
                </span>
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {turn.prompt}
                </span>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
};

export default ConversationTurnTimeline;
