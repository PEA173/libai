/**
 * 全局「可视化 AI 自动操作」覆盖层（AIVisualOperatorOverlay）
 *
 * 三层可视化反馈（遵循 DS_Z 与设计令牌，无硬编码颜色与数字 z-index）：
 * 1. 主视口呼吸边框：一眼分辨当前处于 AI 自动操作态；
 * 2. 目标聚光高亮框 + 虚拟 AI 光标 + 实时中文动作气泡：一眼看清 AI 正在操作哪里、执行什么动作；
 * 3. 底部悬浮控制胶囊：展示动态步骤进度与红色「停止并接管」按钮，随时一键夺回控制权。
 */
import React, { useState } from 'react';
import { Button, Tag, Typography } from 'antd';
import {
  RobotOutlined,
  StopOutlined,
  UpOutlined,
  DownOutlined,
  CheckCircleFilled,
  LoadingOutlined,
} from '@ant-design/icons';
import { useAIOperatorStore } from '@/stores/useAIOperatorStore';
import { DS_Z } from '@/design-system/tokens/layers';

const { Text } = Typography;

export const AIVisualOperatorOverlay: React.FC = () => {
  const active = useAIOperatorStore((s) => s.active);
  const goal = useAIOperatorStore((s) => s.goal);
  const steps = useAIOperatorStore((s) => s.steps);
  const currentStepIndex = useAIOperatorStore((s) => s.currentStepIndex);
  const currentAction = useAIOperatorStore((s) => s.currentAction);
  const targetRect = useAIOperatorStore((s) => s.targetRect);
  const cursorPos = useAIOperatorStore((s) => s.cursorPos);
  const abortAndTakeover = useAIOperatorStore((s) => s.abortAndTakeover);
  const [stepsExpanded, setStepsExpanded] = useState(false);

  if (!active) return null;

  const totalSteps = steps.length;
  const stepBadge = totalSteps > 0 ? `第 ${Math.min(currentStepIndex + 1, totalSteps)}/${totalSteps} 步` : '执行中';

  return (
    <>
      <style>{`
        @keyframes aiOpBorderPulse {
          0%, 100% { box-shadow: inset 0 0 0 2px var(--ds-primary), inset 0 0 18px var(--ds-focus-ring); }
          50% { box-shadow: inset 0 0 0 3px var(--ds-primary), inset 0 0 28px var(--ds-focus-ring); }
        }
        @keyframes aiOpSpotPulse {
          0%, 100% { box-shadow: 0 0 0 2px var(--ds-primary), 0 0 0 6px var(--ds-focus-ring); }
          50% { box-shadow: 0 0 0 3px var(--ds-primary), 0 0 0 10px var(--ds-focus-ring); }
        }
      `}</style>

      {/* 1. 全屏接管态呼吸边框（不拦截鼠标） */}
      <div
        aria-hidden="true"
        data-ai-operator-overlay="border"
        style={{
          position: 'fixed',
          inset: 0,
          pointerEvents: 'none',
          zIndex: DS_Z.topmostBackdrop,
          animation: 'aiOpBorderPulse 2.2s ease-in-out infinite',
        }}
      />

      {/* 2. 目标元素聚光高亮框 */}
      {targetRect && (
        <div
          aria-hidden="true"
          data-ai-operator-overlay="spotlight"
          style={{
            position: 'fixed',
            left: Math.max(2, targetRect.left - 4),
            top: Math.max(2, targetRect.top - 4),
            width: Math.max(16, targetRect.width + 8),
            height: Math.max(16, targetRect.height + 8),
            borderRadius: 8,
            pointerEvents: 'none',
            zIndex: DS_Z.topmost,
            transition: 'left 220ms ease, top 220ms ease, width 220ms ease, height 220ms ease',
            animation: 'aiOpSpotPulse 1.4s ease-in-out infinite',
            background: 'transparent',
          }}
        />
      )}

      {/* 3. 平滑移动的 AI 虚拟光标 + 实时动作气泡 */}
      {cursorPos && (
        <div
          aria-hidden="true"
          data-ai-operator-overlay="cursor"
          style={{
            position: 'fixed',
            left: cursorPos.x,
            top: cursorPos.y,
            pointerEvents: 'none',
            zIndex: DS_Z.topmost,
            transition: 'left 260ms cubic-bezier(0.22, 1, 0.36, 1), top 260ms cubic-bezier(0.22, 1, 0.36, 1)',
            display: 'flex',
            alignItems: 'flex-start',
            gap: 6,
          }}
        >
          <svg
            width="22"
            height="22"
            viewBox="0 0 24 24"
            style={{
              flexShrink: 0,
              filter: 'drop-shadow(0 2px 6px var(--ds-bg-scrim))',
            }}
          >
            <path
              d="M4 3 L4 19 L9.5 14.5 L13.5 21 L16 19.6 L12 13.2 L19 12.2 Z"
              fill="var(--ds-primary)"
              stroke="var(--ds-text-on-brand)"
              strokeWidth="1.6"
              strokeLinejoin="round"
            />
          </svg>
          <div
            style={{
              marginTop: 8,
              padding: '5px 10px',
              borderRadius: 8,
              background: 'var(--ds-text-primary)',
              color: 'var(--ds-surface)',
              fontSize: 12,
              fontWeight: 500,
              lineHeight: 1.4,
              maxWidth: 280,
              boxShadow: 'var(--ds-shadow-md)',
              display: 'flex',
              alignItems: 'center',
              gap: 6,
              whiteSpace: 'nowrap',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
            }}
          >
            <RobotOutlined style={{ color: 'var(--ds-primary)', flexShrink: 0 }} />
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>
              {currentAction || 'AI 正在操作…'}
            </span>
          </div>
        </div>
      )}

      {/* 4. 底部居中悬浮控制胶囊（唯一可交互层：查看动态步骤 + 一键停止并接管） */}
      <div
        data-ai-operator-overlay="hud"
        style={{
          position: 'fixed',
          left: '50%',
          bottom: 24,
          transform: 'translateX(-50%)',
          zIndex: DS_Z.topmost,
          pointerEvents: 'auto',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          gap: 8,
          maxWidth: 'min(640px, 92vw)',
        }}
      >
        {stepsExpanded && totalSteps > 0 && (
          <div
            style={{
              width: '100%',
              padding: '10px 14px',
              borderRadius: 12,
              background: 'var(--ds-surface)',
              border: '1px solid var(--ds-border)',
              boxShadow: 'var(--ds-shadow-lg)',
              display: 'flex',
              flexDirection: 'column',
              gap: 6,
            }}
          >
            {goal && (
              <Text strong style={{ fontSize: 12.5, marginBottom: 2 }}>
                当前任务：{goal}
              </Text>
            )}
            {steps.map((s, idx) => (
              <div
                key={`${idx}-${s.title}`}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  fontSize: 12,
                  color:
                    s.status === 'running'
                      ? 'var(--ds-primary)'
                      : s.status === 'done'
                        ? 'var(--ds-text-secondary)'
                        : 'var(--ds-text-tertiary)',
                  fontWeight: s.status === 'running' ? 600 : 400,
                }}
              >
                {s.status === 'done' ? (
                  <CheckCircleFilled style={{ color: 'var(--ds-success)', fontSize: 13 }} />
                ) : s.status === 'running' ? (
                  <LoadingOutlined style={{ color: 'var(--ds-primary)', fontSize: 13 }} />
                ) : (
                  <span
                    style={{
                      width: 13,
                      height: 13,
                      borderRadius: '50%',
                      border: '1px solid var(--ds-border)',
                      display: 'inline-block',
                      flexShrink: 0,
                    }}
                  />
                )}
                <span>
                  {idx + 1}. {s.title}
                </span>
              </div>
            ))}
          </div>
        )}

        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 10,
            padding: '8px 12px 8px 14px',
            borderRadius: 999,
            background: 'var(--ds-surface)',
            border: '1.5px solid var(--ds-primary)',
            boxShadow: 'var(--ds-shadow-lg)',
            maxWidth: '100%',
          }}
        >
          <Tag
            color="processing"
            icon={<RobotOutlined />}
            style={{ margin: 0, borderRadius: 999, fontWeight: 600, flexShrink: 0 }}
          >
            AI 正在操作 · {stepBadge}
          </Tag>
          <Text
            ellipsis={{ tooltip: currentAction || goal }}
            style={{ fontSize: 13, maxWidth: 280, fontWeight: 500 }}
          >
            {currentAction || goal || '正在执行自动操作…'}
          </Text>
          {totalSteps > 0 && (
            <Button
              size="small"
              type="text"
              icon={stepsExpanded ? <DownOutlined /> : <UpOutlined />}
              onClick={() => setStepsExpanded((v) => !v)}
              style={{ padding: '0 4px', flexShrink: 0 }}
            >
              步骤
            </Button>
          )}
          <Button
            size="small"
            type="primary"
            danger
            icon={<StopOutlined />}
            onClick={abortAndTakeover}
            style={{ borderRadius: 999, flexShrink: 0 }}
          >
            停止并接管
          </Button>
        </div>
      </div>
    </>
  );
};

export default AIVisualOperatorOverlay;
