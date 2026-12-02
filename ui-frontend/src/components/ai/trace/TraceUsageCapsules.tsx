/**
 * T-405：回合用量胶囊（时间线 / 表格两个视图共用）。
 *
 * 只负责画：三枚胶囊的数值由 usageCapsules 的纯函数算好，
 * 没有数据的那一枚干脆不渲染（不显示「—」，更不显示 0）。
 */
import React from 'react';
import type { TraceEvent } from '../../../stores/useTraceStore';
import { traceUsageCapsules } from './usageCapsules';

export interface TraceUsageCapsulesProps {
  /** 这一回合（或整轮）的轨迹事件；用量全部从它们身上读 */
  events: TraceEvent[];
}

export const TraceUsageCapsules: React.FC<TraceUsageCapsulesProps> = ({ events }) => {
  const capsules = traceUsageCapsules(events);
  if (capsules.length === 0) return null;
  return (
    <div
      data-testid="trace-usage-capsules"
      style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 6, padding: '6px 0 4px 2px' }}
    >
      {capsules.map((capsule) => (
        <span
          key={capsule.key}
          data-testid={`usage-capsule-${capsule.key}`}
          title={capsule.hint}
          style={{
            display: 'inline-flex', alignItems: 'center', padding: '2px 9px',
            borderRadius: 'var(--ds-radius-pill)', border: '1px solid var(--ds-separator)',
            background: 'var(--ds-canvas-secondary)', color: 'var(--ds-text-secondary)',
            fontSize: 10.5, fontWeight: 600, fontVariantNumeric: 'tabular-nums',
            whiteSpace: 'nowrap', cursor: 'help',
          }}
        >
          {capsule.value}
        </span>
      ))}
    </div>
  );
};

export default TraceUsageCapsules;
