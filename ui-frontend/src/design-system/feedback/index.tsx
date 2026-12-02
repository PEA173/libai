/* ========================================
 * Design System V1 — Feedback
 * Toast / Alert / Progress / Loading / EmptyState / ErrorState
 * ======================================== */
import React from 'react';
import { App as AntdApp, Alert as AntdAlert, Progress as AntdProgress, Spin, Skeleton } from 'antd';
import type { AlertProps as AntdAlertProps, ProgressProps as AntdProgressProps } from 'antd';
import { Icon, type IconName } from '../icons';
import { MotionGlyph, type GlyphName } from '../motion';
import { Button } from '../primitives';

/* ---------- Toast（统一反馈出口；§56） ---------- */
export interface ToastApi {
  success: (title: string, description?: string) => void;
  info: (title: string, description?: string) => void;
  warning: (title: string, description?: string) => void;
  error: (title: string, description?: string) => void;
}

/** 统一 Toast：必须通过本 Hook 获取，禁止散落 message.success 调用 */
export function useToast(): ToastApi {
  const { message } = AntdApp.useApp();
  return React.useMemo<ToastApi>(
    () => ({
      success: (title, description) => message.success(description ? `${title}：${description}` : title),
      info: (title, description) => message.info(description ? `${title}：${description}` : title),
      warning: (title, description) => message.warning(description ? `${title}：${description}` : title),
      error: (title, description) => message.error(description ? `${title}：${description}` : title),
    }),
    [message],
  );
}

/* ---------- Alert（§服务的告警条） ---------- */
export interface DSAlertProps extends AntdAlertProps {}
export const Alert = React.memo(function Alert({ className, ...rest }: DSAlertProps) {
  return <AntdAlert className={`ds-alert${className ? ` ${className}` : ''}`} {...rest} />;
});

/* ---------- Progress ---------- */
export interface DSProgressProps extends AntdProgressProps {}
export const Progress = React.memo(function Progress({ className, ...rest }: DSProgressProps) {
  return <AntdProgress className={`ds-progress${className ? ` ${className}` : ''}`} {...rest} />;
});

/* ---------- Loading（§53：按场景分级，禁止全产品只有 Loading...） ---------- */

/** 按钮内联加载：文字稳定（antd Button loading 原生满足），这里提供纯图标态 */
export const Spinner = React.memo(function Spinner({ size = 18 }: { size?: number }) {
  return <Spin size={size <= 16 ? 'small' : 'default'} />;
});

/** 面板级加载 */
export const PanelLoading = React.memo(function PanelLoading({
  label = '加载中',
  height = 240,
}: { label?: string; height?: number }) {
  return (
    <div className="ds-loading-panel" style={{ minHeight: height }} role="status">
      <MotionGlyph name="loading" size={40} />
      <span className="ds-loading-label">{label}</span>
    </div>
  );
});

/** 行内加载（列表局部刷新） */
export const InlineLoading = React.memo(function InlineLoading({
  label = '处理中…',
}: { label?: string }) {
  return (
    <span className="ds-inline-loading" role="status">
      <Icon name="loader" size={14} className="ds-spin" />
      {label}
    </span>
  );
});

/** 列表骨架 */
export const ListSkeleton = React.memo(function ListSkeleton({
  rows = 5,
  avatar = false,
}: { rows?: number; avatar?: boolean }) {
  return <Skeleton active paragraph={{ rows }} avatar={avatar} />;
});

/** 卡片骨架 */
export const CardSkeleton = React.memo(function CardSkeleton({ count = 3 }: { count?: number }) {
  return (
    <div className="ds-skeleton-grid">
      {Array.from({ length: count }).map((_, i) => (
        <div key={i} className="ds-skeleton-card">
          <Skeleton active title paragraph={{ rows: 2 }} />
        </div>
      ))}
    </div>
  );
});

/* ---------- EmptyState（§54：SVG/Glyph + 标题 + 说明 + 下一步动作） ---------- */
export interface EmptyStateProps {
  lottie?: GlyphName;
  icon?: IconName;
  title: string;
  description?: React.ReactNode;

  action?: React.ReactNode;
  className?: string;
}

export const EmptyState = React.memo(function EmptyState({
  lottie = 'empty',
  icon,
  title,
  description,
  action,
  className,
}: EmptyStateProps) {
  return (
    <div className={`ds-empty-state${className ? ` ${className}` : ''}`}>
      {icon ? <Icon name={icon} size={44} tone="tertiary" /> : <MotionGlyph name={lottie} size={64} />}
      <h4 className="ds-empty-title">{title}</h4>
      {description && <p className="ds-empty-desc">{description}</p>}
      {action && <div className="ds-empty-action">{action}</div>}
    </div>
  );
});

/* ---------- ErrorState（§55：发生了什么 / 为什么 / 下一步怎么办） ---------- */
export interface ErrorStateProps {
  title: string;
  description?: React.ReactNode;
  /** 为什么：原因说明 */
  reason?: React.ReactNode;
  /** 下一步：重试 / 返回 */
  action?: React.ReactNode;
  onRetry?: () => void;
  retryLabel?: string;
  className?: string;
}

export const ErrorState = React.memo(function ErrorState({
  title,
  description,
  reason,
  action,
  onRetry,
  retryLabel = '重新尝试',
  className,
}: ErrorStateProps) {
  return (
    <div className={`ds-error-state${className ? ` ${className}` : ''}`} role="alert">
      <MotionGlyph name="error" size={56} />
      <h4 className="ds-error-title">{title}</h4>
      {description && <p className="ds-error-desc">{description}</p>}
      {reason && <p className="ds-error-reason">{reason}</p>}
      {(action || onRetry) && (
        <div className="ds-error-action">
          {onRetry && (
            <Button variant="primary" onClick={onRetry}>
              {retryLabel}
            </Button>
          )}
          {action}
        </div>
      )}
    </div>
  );
});