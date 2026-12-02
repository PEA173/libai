/**
 * T-239：同步进度面板。
 *
 * 目标形态：进度条 + 「73/74 · 99%」+ 当前分类 + 已用时间；
 * 失败数 >0 才显示（红色）；完成后留 SYNC_DONE_LINGER_MS 再淡出；
 * 点开可看每个分类的明细；卡住 10 分钟只说"似乎中断了（可重试）"。
 *
 * 所有入参都可在测试里覆盖（不传就读 store），这样组件不依赖后端也能被钉死。
 */
import { useEffect, useState } from 'react';
import { Button, Progress, Tag } from 'antd';
import { useRankingStore } from '../../stores/useRankingStore';
import type { SyncProgress } from '../../services/rankingApi';
import { SYNC_LAST_FAILED } from '../../design-system/copy/plainCopy';
import {
  SYNC_DONE_LINGER_MS,
  SYNC_STALL_MS,
  describeSyncProgress,
  progressAdvanceKey,
} from './syncProgressModel';

export interface SyncProgressPanelProps {
  /** 顶栏用：更窄的进度条、不显示明细开关 */
  compact?: boolean;
  progress?: SyncProgress | null;
  isRunning?: boolean;
  lastSyncError?: string | null;
  /** 进度最后一次"真的推进"的时刻（毫秒时间戳） */
  progressUpdatedAt?: number | null;
  now?: () => number;
  stallMs?: number;
  doneLingerMs?: number;
  /** 点"重试"/"同步"（两件事同一个动作：再触发一次同步） */
  onRetry?: () => void;
}

const STATUS_TEXT: Record<string, string> = {
  success: '成功',
  failed: '失败',
  skipped: '跳过',
  syncing: '同步中',
  pending: '待同步',
};

export default function SyncProgressPanel(props: SyncProgressPanelProps) {
  const storeProgress = useRankingStore((s) => s.syncProgress);
  const storeRunning = useRankingStore((s) => s.isSyncRunning);
  const storeError = useRankingStore((s) => s.lastSyncError);
  const storeUpdatedAt = useRankingStore((s) => s.syncProgressUpdatedAt);

  const progress = props.progress !== undefined ? props.progress : storeProgress;
  const isRunning = props.isRunning !== undefined ? props.isRunning : storeRunning;
  const lastSyncError = props.lastSyncError !== undefined ? props.lastSyncError : storeError;
  const updatedAt = props.progressUpdatedAt !== undefined ? props.progressUpdatedAt : storeUpdatedAt;

  const advanceKey = progressAdvanceKey(progress);
  const view = describeSyncProgress({
    isRunning,
    progress,
    now: (props.now ?? Date.now)(),
    lastAdvanceAt: updatedAt ?? null,
    stallMs: props.stallMs ?? SYNC_STALL_MS,
  });

  const [lingerExpired, setLingerExpired] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);

  // 完成态只停留几秒（用户要求"不要一直挂着"）
  useEffect(() => {
    setLingerExpired(false);
    if (isRunning || view.phase !== 'done') return;
    const timer = setTimeout(() => setLingerExpired(true), props.doneLingerMs ?? SYNC_DONE_LINGER_MS);
    return () => clearTimeout(timer);
  }, [advanceKey, isRunning, view.phase, props.doneLingerMs]);

  const showDone = !isRunning && view.phase === 'done' && !lingerExpired;
  const showFailed = !isRunning && !showDone && Boolean(lastSyncError);
  if (!isRunning && !showDone && !showFailed) return null;

  const retry = () => { props.onRetry?.(); };
  const muted = { fontSize: 11, color: 'var(--ds-text-secondary)' } as const;

  return (
    <div
      data-testid="sync-progress-panel"
      style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'nowrap', minWidth: 0 }}>
        {view.total > 0 && (
          <span data-testid="sync-progress-bar" style={{ display: 'inline-flex', alignItems: 'center', width: props.compact ? 72 : 132, flex: '0 0 auto' }}>
            <Progress
              percent={view.percent}
              showInfo={false}
              status={isRunning ? 'active' : 'success'}
              size={{ height: 6 }}
              style={{ margin: 0, width: '100%' }}
            />
          </span>
        )}
        {Boolean(view.headline) && (
          <span data-testid="sync-progress-headline" style={{ ...muted, whiteSpace: 'nowrap' }}>
            {view.headline}
          </span>
        )}
        {view.currentCategory && (
          <span data-testid="sync-progress-category" style={{ ...muted, whiteSpace: 'nowrap' }}>
            当前分类 {view.currentCategory}
          </span>
        )}
        {view.elapsedText && (
          <span data-testid="sync-progress-elapsed" style={{ ...muted, whiteSpace: 'nowrap' }}>
            {view.elapsedText}
          </span>
        )}
        {view.failedCount > 0 && (
          <Tag
            data-testid="sync-progress-failed"
            color="error"
            style={{ fontSize: 10, lineHeight: '16px', margin: 0 }}
          >
            {view.failedText}
          </Tag>
        )}
        {!props.compact && view.detailRows.length > 0 && (
          <Button
            data-testid="sync-progress-details-toggle"
            type="link"
            size="small"
            style={{ fontSize: 11, padding: 0 }}
            onClick={() => setDetailsOpen((v) => !v)}
          >
            {detailsOpen ? '收起分类明细' : '查看分类明细'}
          </Button>
        )}
      </div>

      {view.stalled && (
        <span data-testid="sync-progress-stalled" style={{ ...muted, whiteSpace: 'nowrap' }}>
          {view.stalledText}
          <Button type="link" size="small" style={{ fontSize: 11, padding: '0 4px' }} onClick={retry}>
            重试
          </Button>
        </span>
      )}

      {showFailed && (
        <span data-testid="sync-progress-error" style={{ ...muted, whiteSpace: 'nowrap' }}>
          {SYNC_LAST_FAILED}
          <Button
            data-testid="sync-progress-error-retry"
            type="link"
            size="small"
            style={{ fontSize: 11, padding: '0 4px' }}
            onClick={retry}
          >
            重试
          </Button>
        </span>
      )}

      {detailsOpen && view.detailRows.length > 0 && (
        <div
          data-testid="sync-progress-details"
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fill, minmax(150px, 1fr))',
            gap: '2px 10px',
            maxHeight: 140,
            overflowY: 'auto',
            padding: '4px 0',
          }}
        >
          {view.detailRows.map((row) => (
            <span
              key={`${row.category}-${row.status}`}
              style={{
                ...muted,
                color: row.status === 'failed' ? 'var(--ds-error)' : muted.color,
                whiteSpace: 'nowrap',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
              }}
            >
              {row.category} · {STATUS_TEXT[row.status] ?? row.status}
              {typeof row.count === 'number' ? ` · ${row.count} 本` : ''}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
