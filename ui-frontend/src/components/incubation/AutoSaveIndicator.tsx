/**
 * AutoSaveIndicator - 自动保存状态指示（spec 九/十）
 *
 * 反馈「保存中… / 已保存」状态，不是手动保存入口——孵化中心遵循自动保存原则。
 * 保存失败时显示红色警示并提供重试（运行规则 v1.0 第六节：
 * 保存失败不得静默丢失内容，必须提示保存状态并支持再次提交）。
 */
import React from 'react';
import { Typography } from 'antd';
import {
  LoadingOutlined,
  ClockCircleOutlined,
  WarningOutlined,
} from '@ant-design/icons';
import type { AutoSaveStatus } from '@/hooks/useAutoSaveIncubation';

const { Text } = Typography;

interface AutoSaveIndicatorProps {
  status: AutoSaveStatus;
  isDark: boolean;
  /** 最后保存时间（ISO），用于「最后保存：xx」文案 */
  lastSavedAt?: string | null;
  /** 保存失败后的重试入口（再次提交失败内容） */
  onRetry?: () => void;
}

/** 相对时间展示：刚刚 / N 分钟前 */
function formatSavedTime(iso?: string | null): string {
  if (!iso) return '尚未保存';
  const diff = Date.now() - new Date(iso).getTime();
  if (diff < 60_000) return '刚刚';
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  return `${Math.floor(diff / 86_400_000)} 天前`;
}

/** 超过这个天数就提醒「已有 N 天未保存」（T-212：4 天前旁边什么提示都没有） */
export const STALE_SAVE_DAYS = 3;

/**
 * 陈旧提醒的天数；未超过阈值返回 null。
 * 只对**最后一次真实保存**算：项目很久没动过时，用户看到「4 天前」会以为
 * 刚刚自动保存过——一句话把事实说出来，不夸张、不弹窗、不改变任何状态。
 */
export function staleSaveDays(iso?: string | null): number | null {
  if (!iso) return null;
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return null;
  const days = Math.floor((Date.now() - t) / 86_400_000);
  return days > STALE_SAVE_DAYS ? days : null;
}

export const AutoSaveIndicator: React.FC<AutoSaveIndicatorProps> = ({
  status,
  isDark,
  lastSavedAt,
  onRetry,
}) => {
  const muted = 'var(--ds-text-tertiary)';
  const saved = 'var(--ds-success-500)';

  if (status === 'saving') {
    return (
      <Text style={{ color: muted, fontSize: 12 }}>
        <LoadingOutlined /> 保存中…
      </Text>
    );
  }
  if (status === 'error') {
    return (
      <Text
        type="danger"
        style={{ fontSize: 12, cursor: onRetry ? 'pointer' : 'default' }}
        onClick={onRetry}
        role={onRetry ? 'button' : undefined}
        aria-label="保存失败，点击重试"
      >
        <WarningOutlined /> 保存失败，点击重试
      </Text>
    );
  }
  if (status === 'saved') {
    return (
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, color: isDark ? 'var(--ds-alpha-white-50)' : 'var(--ds-text-tertiary)', fontSize: 11.5 }}>
        <span
          style={{
            width: 6,
            height: 6,
            borderRadius: '50%',
            background: saved,
            display: 'inline-block',
          }}
          aria-hidden
        />
        已保存 · {formatSavedTime(lastSavedAt)}
      </span>
    );
  }
  const staleDays = staleSaveDays(lastSavedAt);
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12, color: muted }}>
      <ClockCircleOutlined />
      最后保存：{formatSavedTime(lastSavedAt)}
      {staleDays !== null && (
        <span
          data-testid="stale-save-hint"
          style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}
        >
          · 已有 {staleDays} 天未保存
        </span>
      )}
    </span>
  );
};

export default AutoSaveIndicator;