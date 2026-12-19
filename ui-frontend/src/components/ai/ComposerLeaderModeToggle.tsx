/**
 * ComposerLeaderModeToggle — 指挥模式状态提示（自适应，无手动开关）
 *
 * 用户 2026-12-19：不应该自适应吗，怎么还让用户选。
 * 判定在 lib/autoLeaderMode（发送路径逐轮自动判）：复杂多步任务自动进入
 * 指挥模式，简单聊天/单步写作自动不开。这里只做状态明示——本轮自动进入时
 * 显示「指挥·自动」并说明为什么；没进入时不占位。不是开关，点不了。
 *
 * 旧 props（enabled/onChange）保留兼容既有调用点但已忽略：状态真源是
 * autoLeaderMode 的本轮判定，不再由用户切换。
 */
import React, { useSyncExternalStore } from 'react';
import { Tooltip } from 'antd';
import { CrownOutlined } from '@ant-design/icons';
import { AI_COMPOSER_METRICS } from './AiPanelAnatomy';
import {
  getLastLeaderVerdict,
  subscribeLeaderVerdict,
} from '@/lib/autoLeaderMode';

/** 兼容旧调用方：本轮是否自动进入指挥模式 */
export function readLeaderMode(): boolean {
  return getLastLeaderVerdict()?.active === true;
}

/** 已废弃：指挥模式自适应判定，不再接受手动写入（保留空实现兼容旧调用） */
export function writeLeaderMode(_next: boolean): void {
  // 自适应：状态由发送路径判定写入，手动写入无效
}

export function useLeaderMode(): [boolean, (next: boolean) => void] {
  const active = useSyncExternalStore(
    subscribeLeaderVerdict,
    readLeaderMode,
    readLeaderMode,
  );
  return [active, writeLeaderMode];
}

export interface ComposerLeaderModeToggleProps {
  /** @deprecated 自适应后忽略，状态来自本轮判定 */
  enabled?: boolean;
  /** @deprecated 自适应后忽略 */
  onChange?: (next: boolean) => void;
  disabled?: boolean;
}

export const ComposerLeaderModeToggle: React.FC<ComposerLeaderModeToggleProps> = () => {
  const verdict = useSyncExternalStore(
    subscribeLeaderVerdict,
    getLastLeaderVerdict,
    getLastLeaderVerdict,
  );

  // 本轮没自动进入：不占位、不解释（简单任务底行保持干净）
  if (!verdict?.active) return null;

  return (
    <Tooltip title={verdict.why} placement="top">
      <span
        role="status"
        data-testid="ai-composer-leader-mode"
        data-auto="1"
        aria-label="本轮已自动进入指挥模式"
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 4,
          height: AI_COMPOSER_METRICS.controlSize,
          padding: '0 8px',
          borderRadius: AI_COMPOSER_METRICS.radius,
          border: '1px solid var(--ds-accent)',
          background: 'var(--ds-surface-selected)',
          color: 'var(--ds-accent)',
          fontSize: 12,
          fontWeight: 600,
          flexShrink: 0,
          cursor: 'default',
        }}
      >
        <CrownOutlined style={{ fontSize: AI_COMPOSER_METRICS.iconSize }} />
        <span>指挥·自动</span>
      </span>
    </Tooltip>
  );
};

export default ComposerLeaderModeToggle;
