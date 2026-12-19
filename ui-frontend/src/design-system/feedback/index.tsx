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
  height = 160,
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

/**
 * 加载骨架（P0-4）：轮廓贴真实布局——cards=封面区+标题/简介/统计行（书架作品卡），
 * list=可选封面缩略图+标题/说明行（扫榜榜单行、弹窗列表行）。
 * 容器高度随骨架行数收，不撑满屏；label 有则可见小字，无则只作无障碍状态名。
 */
export interface LoadingSkeletonProps {
  variant?: 'cards' | 'list';
  count?: number;
  /** list 变体是否带封面缩略图轮廓（扫榜行有、普通列表行无） */
  thumb?: boolean;
  label?: string;
  className?: string;
}

export const LoadingSkeleton = React.memo(function LoadingSkeleton({
  variant = 'list',
  count = 4,
  thumb = false,
  label,
  className,
}: LoadingSkeletonProps) {
  return (
    <div
      className={`ds-loading-skeleton${className ? ` ${className}` : ''}`}
      role="status"
      aria-label={label ?? '加载中'}
      aria-busy="true"
    >
      {label && <div className="ds-loading-skeleton-label">{label}</div>}
      {variant === 'cards' ? (
        <div className="ds-skeleton-grid" aria-hidden="true">
          {Array.from({ length: count }).map((_, i) => (
            <div key={i} className="ds-skeleton-card ds-skeleton-book-card">
              <div className="ds-skeleton-block ds-skeleton-cover" />
              <div className="ds-skeleton-lines">
                <div className="ds-skeleton-block ds-skeleton-line ds-skeleton-line-title" />
                <div className="ds-skeleton-block ds-skeleton-line" />
                <div className="ds-skeleton-block ds-skeleton-line ds-skeleton-line-short" />
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="ds-skeleton-list" aria-hidden="true">
          {Array.from({ length: count }).map((_, i) => (
            <div key={i} className="ds-skeleton-row">
              {thumb && <div className="ds-skeleton-block ds-skeleton-thumb" />}
              <div className="ds-skeleton-lines">
                <div className="ds-skeleton-block ds-skeleton-line ds-skeleton-line-title" />
                <div className="ds-skeleton-block ds-skeleton-line" />
                <div className="ds-skeleton-block ds-skeleton-line ds-skeleton-line-short" />
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
});

/* ---------- EmptyState（§54 + P0-4：小图标 + 一句说明 + 一个主行动） ----------
 * 容器高度随内容收（不撑满屏、无大白卡，自身无底色/边框，贴画布或父卡）；
 * default 给主区空态，compact 给窄栏/卡内/弹窗。调用方不要再套一层大白卡。
 * 文案由调用方给原文，action 只放页面已有的主行动，不编造功能。 */
export interface EmptyStateProps {
  lottie?: GlyphName;
  icon?: IconName;
  title: string;
  description?: React.ReactNode;
  action?: React.ReactNode;
  size?: 'default' | 'compact';
  className?: string;
}

export const EmptyState = React.memo(function EmptyState({
  lottie = 'empty',
  icon,
  title,
  description,
  action,
  size = 'default',
  className,
}: EmptyStateProps) {
  return (
    <div className={`ds-empty-state${size === 'compact' ? ' ds-empty-state-compact' : ''}${className ? ` ${className}` : ''}`}>
      {icon ? (
        <span className="ds-empty-icon" aria-hidden="true">
          <Icon name={icon} size={24} tone="tertiary" />
        </span>
      ) : (
        <MotionGlyph name={lottie} size={40} />
      )}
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