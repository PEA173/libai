/**
 * ComposerLeaderModeToggle — 输入框会话级「指挥模式」开关（默认关闭）
 *
 * 纪律：
 * 1. 仅作用于当前 sessionId，切换或新建会话默认关闭，绝不污染全局、不无故消耗额外 Token；
 * 2. 开启后由后端在当前回合注入主从拆解与「执行/验收分离」指挥契约，并记录 JSONL 审计事件；
 * 3. 尺寸与色彩完全对齐 AI_COMPOSER_METRICS 与 var(--ds-*) 令牌。
 */
import React, { useSyncExternalStore } from 'react';
import { Tooltip } from 'antd';
import { CrownOutlined } from '@ant-design/icons';
import { AI_COMPOSER_METRICS } from './AiPanelAnatomy';

/** 会话级共享状态（不持久化：刷新/新会话默认关闭，三处面板同一份真值） */
let leaderEnabled = false;
const leaderListeners = new Set<() => void>();
export function readLeaderMode(): boolean { return leaderEnabled; }
export function writeLeaderMode(next: boolean): void {
  leaderEnabled = next;
  leaderListeners.forEach((fn) => fn());
}
export function useLeaderMode(): [boolean, (next: boolean) => void] {
  const enabled = useSyncExternalStore(
    (fn) => { leaderListeners.add(fn); return () => leaderListeners.delete(fn); },
    readLeaderMode, readLeaderMode,
  );
  return [enabled, writeLeaderMode];
}

export interface ComposerLeaderModeToggleProps {
  enabled: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
}

export const ComposerLeaderModeToggle: React.FC<ComposerLeaderModeToggleProps> = ({
  enabled,
  onChange,
  disabled = false,
}) => {
  const tip = enabled
    ? '指挥模式已开启（仅当前会话生效）：主助手先拆解任务与验收标准，完成后独立自检再交付。点击关闭。'
    : '指挥模式（默认关闭，仅对当前会话生效）：处理复杂多步任务时开启，自动拆解范围、分步执行并独立验收。';

  return (
    <Tooltip title={tip} placement="top">
      <button
        type="button"
        data-testid="ai-composer-leader-mode"
        aria-pressed={enabled}
        aria-label={enabled ? '关闭当前会话指挥模式' : '开启当前会话指挥模式'}
        disabled={disabled}
        onClick={() => onChange(!enabled)}
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 4,
          height: AI_COMPOSER_METRICS.controlSize,
          minWidth: AI_COMPOSER_METRICS.controlSize,
          padding: enabled ? '0 8px' : 0,
          borderRadius: AI_COMPOSER_METRICS.radius,
          border: enabled ? '1px solid var(--ds-accent)' : '1px solid transparent',
          background: enabled ? 'var(--ds-surface-selected)' : 'transparent',
          color: enabled ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
          fontSize: 12,
          fontWeight: enabled ? 600 : 400,
          cursor: disabled ? 'not-allowed' : 'pointer',
          opacity: disabled ? 0.5 : 1,
          transition: 'all 150ms ease',
          flexShrink: 0,
        }}
      >
        <CrownOutlined style={{ fontSize: AI_COMPOSER_METRICS.iconSize }} />
        {enabled && <span>指挥</span>}
      </button>
    </Tooltip>
  );
};

export default ComposerLeaderModeToggle;
