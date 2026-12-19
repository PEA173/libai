/**
 * @deprecated 死文件（2026-12-19 功能漏排查 C-04 标注）：零生产引用，
 * 仅专属测试还在 import。AI 面板已统一为 GlobalAIAssistant 一个面板
 * 按上下文切换（见 components/ai/panelCapabilities.ts），不要再往
 * 本文件接新能力。本批先标注不删：整删需连带专属测试一起处理，
 * 与并行修复批同改易冲突，留待统一死代码清理批整删。
 */
/**
 * T-458：头部「统计」按钮的弹层 —— 本会话用量。
 *
 * 只显示真的采到的数：token 用量来自 usage，平均首字延迟来自 usage.ttftMs，
 * 平均单轮用时来自 turnElapsedSecs。一样都没有就只说一句「这一轮还没采到用量」，
 * 不显示 0、不显示估算（用户明确要求：没有数据就不显示数字）。
 *
 * 结构纪律：弹层**不加全屏遮罩**——遮罩会盖住触发按钮，用户再点那颗按钮就点不动
 * （实测：加上遮罩后 stats 那颗按钮点不到，这正是「按钮不可用」的复刻）。
 * 收起靠「点弹层外面」：文档级 mousedown，命中弹层内部就忽略。
 */
import React, { useEffect, useRef } from 'react';
import { DS_Z } from '@/design-system/tokens/layers';
import { SESSION_STATS_TITLE, SESSION_STATS_EMPTY } from '@/design-system/copy/plainCopy';
import type { SessionUsageStats } from './sessionUsageStats';

export interface SessionUsageStatsCardProps {
  /** 弹层正在显示 */
  open: boolean;
  stats: SessionUsageStats;
  onClose: () => void;
  testId?: string;
}

const rowStyle: React.CSSProperties = {
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'space-between',
  gap: 16,
  fontSize: 12,
  lineHeight: '20px',
  color: 'var(--ds-text-secondary)',
};

const valueStyle: React.CSSProperties = {
  color: 'var(--ds-text-primary)',
  fontWeight: 600,
  fontVariantNumeric: 'tabular-nums',
};

/** 只渲染有数据的行：undefined / null 一律不出现 */
export function sessionStatsRows(stats: SessionUsageStats): Array<{ label: string; value: string }> {
  const rows: Array<{ label: string; value: string }> = [];
  rows.push({ label: '轮次', value: String(stats.rounds) });
  rows.push({ label: '你的发言', value: String(stats.userTurns) });
  if (stats.hasUsage && stats.totalTokens !== undefined) {
    rows.push({ label: '输入 tokens', value: String(stats.promptTokens ?? 0) });
    rows.push({ label: '输出 tokens', value: String(stats.completionTokens ?? 0) });
    rows.push({ label: '合计 tokens', value: String(stats.totalTokens) });
  }
  if (stats.avgTtftMs != null) {
    rows.push({ label: '平均首字延迟', value: stats.avgTtftMs + ' ms' });
  }
  if (stats.avgTurnSecs != null) {
    rows.push({ label: '平均单轮用时', value: stats.avgTurnSecs + ' s' });
  }
  return rows;
}

export const SessionUsageStatsCard: React.FC<SessionUsageStatsCardProps> = ({
  stats,
  open,
  onClose,
  testId = 'session-usage-stats-card',
}) => {
  const boxRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!boxRef.current) return;
      const target = e.target as Node | null;
      if (target && boxRef.current.contains(target)) return;
      onClose();
    };
    document.addEventListener('mousedown', onDown, true);
    return () => document.removeEventListener('mousedown', onDown, true);
  }, [open, onClose]);

  if (!open) return null;
  const rows = sessionStatsRows(stats);
  return (
    <div
      ref={boxRef}
      role="dialog"
      aria-label={SESSION_STATS_TITLE}
      data-testid={testId}
      style={{
        position: 'absolute',
        top: 34,
        right: 0,
        zIndex: DS_Z.panel,
        minWidth: 208,
        padding: '10px 12px',
        display: 'flex',
        flexDirection: 'column',
        gap: 6,
        background: 'var(--ds-bg-elevated)',
        border: '1px solid var(--ds-border)',
        borderRadius: 'var(--ds-radius-panel)',
        boxShadow: 'var(--ds-shadow-popover)',
      }}
    >
      <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>{SESSION_STATS_TITLE}</div>
      {rows.map((r) => (
        <div key={r.label} style={rowStyle}>
          <span>{r.label}</span>
          <span style={valueStyle} data-stat={r.label}>{r.value}</span>
        </div>
      ))}
      {!stats.hasUsage && stats.avgTtftMs == null && (
        <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', lineHeight: '18px' }}>{SESSION_STATS_EMPTY}</div>
      )}
    </div>
  );
};

export default SessionUsageStatsCard;
