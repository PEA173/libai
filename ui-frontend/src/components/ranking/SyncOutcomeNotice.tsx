/**
 * T-241：同步黄条（只在"真该说话"的时候出现）。
 *
 * 判据全在 `judgeSyncNotice` 里（三态：none / not-advanced / failed），
 * 这里只负责把那一句话画出来 —— 组件本身不做任何判定，避免两套口径打架。
 *
 * 注意：kind==='failed' 的可见文案由进度面板（T-239 的 sync-progress-error）负责，
 * 本组件只在 not-advanced 时出面，免得同一句话在顶栏里挨着说两遍。
 */
import { Alert, Button } from 'antd';
import type { SyncNotice } from './syncProgressModel';

export interface SyncOutcomeNoticeProps {
  notice: SyncNotice;
  /** 点"重试"= 再触发一次同步 */
  onRetry?: () => void;
  /** 关闭警示条 */
  onClose?: () => void;
}

export default function SyncOutcomeNotice({ notice, onRetry, onClose }: SyncOutcomeNoticeProps) {
  if (notice.kind !== 'not-advanced' || !notice.text) return null;

  return (
    <Alert
      data-testid="sync-outcome-notice"
      type="warning"
      showIcon
      closable={!!onClose}
      onClose={onClose}
      style={{ marginBottom: 10, padding: '4px 10px' }}
      description={
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 12 }}>
          {notice.text}
          {onRetry && (
            <Button
              data-testid="sync-outcome-retry"
              type="link"
              size="small"
              style={{ fontSize: 12, padding: 0 }}
              onClick={onRetry}
            >
              重试
            </Button>
          )}
        </span>
      }
    />
  );
}
