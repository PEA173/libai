/* ========================================
 * Design System V1 — Patterns（页面信息架构模式）
 * PageHeader / Section / InfoRow / StatGrid / SettingsLayout
 * ======================================== */
import React from 'react';
import { Icon, type IconName } from '../icons';
import { Stack } from '../layout';
import { Motion } from '../motion';

/* ---------- PageHeader（§17：Eyebrow + 标题 + 说明 + Primary Action） ---------- */
export interface PageHeaderProps {
  /** 面包屑 / Eyebrow（可选，如 "工作区 / 我的小说"） */
  eyebrow?: React.ReactNode;
  title: React.ReactNode;
  description?: React.ReactNode;
  /** 标题区右侧 Primary Action（每页最多 1 个） */
  actions?: React.ReactNode;
  className?: string;
}

export const PageHeader = React.memo(function PageHeader({
  eyebrow,
  title,
  description,
  actions,
  className,
}: PageHeaderProps) {
  return (
    <header className={`ds-page-header${className ? ` ${className}` : ''}`}>
      <div className="ds-page-header-main">
        {eyebrow && <div className="ds-page-eyebrow">{eyebrow}</div>}
        <h1 className="ds-page-title">{title}</h1>
        {description && <p className="ds-page-desc">{description}</p>}
      </div>
      {actions && <div className="ds-page-actions">{actions}</div>}
    </header>
  );
});

/* ---------- Section（§18：优先空间，不要大量 Border） ---------- */
export interface SectionProps {
  title?: React.ReactNode;
  description?: React.ReactNode;
  /** 区块右上角轻量操作 */
  extra?: React.ReactNode;
  className?: string;
  children?: React.ReactNode;
}

export const Section = React.memo(function Section({
  title,
  description,
  extra,
  className,
  children,
}: SectionProps) {
  return (
    <section className={`ds-section${className ? ` ${className}` : ''}`}>
      {(title || description || extra) && (
        <header className="ds-section-header">
          <div>
            {title && <h2 className="ds-section-title">{title}</h2>}
            {description && <p className="ds-section-desc">{description}</p>}
          </div>
          {extra && <div className="ds-section-extra">{extra}</div>}
        </header>
      )}
      {children}
    </section>
  );
});

/* ---------- InfoRow（§25：Icon + Label + Value） ---------- */
export interface InfoRowProps {
  icon?: IconName;
  label: React.ReactNode;
  value?: React.ReactNode;
  /** value 语义色 */
  tone?: 'default' | 'secondary' | 'success' | 'warning' | 'error' | 'accent';
  className?: string;
}

export const InfoRow = React.memo(function InfoRow({
  icon,
  label,
  value,
  tone = 'default',
  className,
}: InfoRowProps) {
  return (
    <div className={`ds-info-row${className ? ` ${className}` : ''}`}>
      <span className="ds-info-label">
        {icon && <Icon name={icon} size={15} tone="tertiary" />}
        {label}
      </span>
      <span className={`ds-info-value ds-info-value-${tone}`}>{value}</span>
    </div>
  );
});

/* ---------- StatGrid（§26：两列信息，属性速览） ---------- */
export interface StatGridItem {
  label: React.ReactNode;
  value: React.ReactNode;
  icon?: IconName;
  tone?: 'default' | 'secondary' | 'success' | 'warning' | 'error' | 'accent';
}

export const StatGrid = React.memo(function StatGrid({
  items,
  columns = 2,
  className,
}: {
  items: StatGridItem[];
  columns?: 2 | 3 | 4;
  className?: string;
}) {
  return (
    <div className={`ds-stat-grid ds-stat-grid-${columns}${className ? ` ${className}` : ''}`}>
      {items.map((item, i) => (
        <div key={i} className="ds-stat-cell">
          {item.icon && <Icon name={item.icon} size={15} tone="tertiary" />}
          <div className="ds-stat-text">
            <span className="ds-stat-label">{item.label}</span>
            <span className={`ds-stat-value ds-info-value-${item.tone || 'default'}`}>{item.value}</span>
          </div>
        </div>
      ))}
    </div>
  );
});

/* ---------- SettingsLayout（§40：macOS Settings 式左侧菜单 + 右侧内容） ---------- */
export interface SettingsNavItem {
  key: string;
  label: string;
  icon?: IconName;
}

export interface SettingsLayoutProps {
  items: SettingsNavItem[];
  activeKey: string;
  onChange: (key: string) => void;
  children?: React.ReactNode;
  /** 右侧内容 key（用于切换动效） */
  contentKey?: string;
  className?: string;
}

export const SettingsLayout = React.memo(function SettingsLayout({
  items,
  activeKey,
  onChange,
  children,
  contentKey,
  className,
}: SettingsLayoutProps) {
  return (
    <div className={`ds-settings-layout${className ? ` ${className}` : ''}`}>
      <nav className="ds-settings-nav" aria-label="设置分类">
        <Stack gap={1}>
          {items.map((item) => (
            <button
              key={item.key}
              type="button"
              className={`ds-settings-nav-item${item.key === activeKey ? ' ds-settings-nav-item-active' : ''}`}
              onClick={() => onChange(item.key)}
              aria-current={item.key === activeKey ? 'page' : undefined}
            >
              {item.icon && <Icon name={item.icon} size={16} tone={item.key === activeKey ? 'accent' : 'default'} />}
              {item.label}
            </button>
          ))}
        </Stack>
      </nav>
      <div className="ds-settings-content">
        <Motion kind="fade-in" key={contentKey ?? activeKey}>
          {children}
        </Motion>
      </div>
    </div>
  );
});
export { CompactNote } from './CompactNote';
export type { CompactNoteProps } from './CompactNote';
