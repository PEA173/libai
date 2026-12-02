/* ========================================
 * Design System V1 — Surfaces
 * 空间层级（§12/§77）：Page → Workspace → Panel → Floating → Popover → Dialog
 * 层级越高：blur ↑ / elevation ↑ / shadow ↑（但不能无限提高对比度）
 * ======================================== */
import React from 'react';
import { Card as AntdCard, type CardProps as AntdCardProps } from 'antd';

export type SurfaceVariant = 'canvas' | 'surface' | 'elevated' | 'glass' | 'floating';

export interface SurfaceProps extends React.HTMLAttributes<HTMLDivElement> {
  variant?: SurfaceVariant;
  /** 圆角 token：small/control/card/panel/floating/large */
  radius?: 'small' | 'control' | 'card' | 'panel' | 'floating' | 'large';
  padding?: number | string;
}

/** 基础表面：所有面板/卡片的几何基座 */
export const Surface = React.memo(function Surface({
  variant = 'surface',
  radius = 'card',
  padding,
  className,
  style,
  ...rest
}: SurfaceProps) {
  return (
    <div
      className={`ds-surface ds-surface-${variant} ds-radius-${radius}${className ? ` ${className}` : ''}`}
      style={{ padding: padding !== undefined ? padding : undefined, ...style }}
      {...rest}
    />
  );
});

/* ---------- Card（独立对象/独立任务才允许使用，§27） ---------- */
export interface DSCardProps extends AntdCardProps {}
export const Card = React.memo(function Card({ className, ...rest }: DSCardProps) {
  return <AntdCard className={`ds-card${className ? ` ${className}` : ''}`} {...rest} />;
});

/* ---------- Panel（Header / Content / Footer 三明治结构，§22） ---------- */
export interface PanelProps extends Omit<React.HTMLAttributes<HTMLDivElement>, 'title'> {
  /** antd 风格 title */
  title?: React.ReactNode;
  description?: React.ReactNode;
  /** 右上角操作（关闭按钮等） */
  actions?: React.ReactNode;
  footer?: React.ReactNode;
  radius?: 'card' | 'panel' | 'floating';
}

export const Panel = React.memo(function Panel({
  title,
  description,
  actions,
  footer,
  radius = 'panel',
  className,
  children,
  ...rest
}: PanelProps) {
  return (
    <section
      className={`ds-panel ds-radius-${radius}${className ? ` ${className}` : ''}`}
      {...rest}
    >
      {(title || description || actions) && (
        <header className="ds-panel-header">
          <div className="ds-panel-heading">
            {title && <h3 className="ds-panel-title">{title}</h3>}
            {description && <p className="ds-panel-desc">{description}</p>}
          </div>
          {actions && <div className="ds-panel-actions">{actions}</div>}
        </header>
      )}
      <div className="ds-panel-content">{children}</div>
      {footer && <footer className="ds-panel-footer">{footer}</footer>}
    </section>
  );
});

/* ---------- GlassPanel（半透明 + blur + 轻边框 + 柔和阴影，§12） ---------- */
export interface GlassPanelProps extends React.HTMLAttributes<HTMLDivElement> {
  blur?: 'sm' | 'md' | 'lg';
  radius?: 'card' | 'panel' | 'floating';
}

export const GlassPanel = React.memo(function GlassPanel({
  blur = 'md',
  radius = 'panel',
  className,
  style,
  ...rest
}: GlassPanelProps) {
  return (
    <div
      className={`ds-glass ds-blur-${blur} ds-radius-${radius}${className ? ` ${className}` : ''}`}
      style={style}
      {...rest}
    />
  );
});

/* ---------- FloatingPanel（悬浮层：AI 面板 / 弹出工具） ---------- */
export interface FloatingPanelProps extends React.HTMLAttributes<HTMLDivElement> {
  radius?: 'floating' | 'panel' | 'large';
}

export const FloatingPanel = React.memo(function FloatingPanel({
  radius = 'floating',
  className,
  style,
  ...rest
}: FloatingPanelProps) {
  return (
    <div
      className={`ds-floating ds-radius-${radius}${className ? ` ${className}` : ''}`}
      style={style}
      {...rest}
    />
  );
});