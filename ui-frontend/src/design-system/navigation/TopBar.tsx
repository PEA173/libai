/* ========================================
 * Design System V1 — TopBar / Tabs / Breadcrumb
 * ======================================== */
import React from 'react';
import { Tabs as AntdTabs, Breadcrumb as AntdBreadcrumb } from 'antd';
import type { TabsProps as AntdTabsProps, BreadcrumbProps as AntdBreadcrumbProps } from 'antd';

/* ---------- TopBar（玻璃顶栏；具体内容由 MainLayout 注入） ---------- */
export interface TopBarProps extends React.HTMLAttributes<HTMLElement> {
  /** 左侧：品牌 / 导航入口 / 面包屑 */
  left?: React.ReactNode;
  /** 中间：上下文标题等（一般不使用） */
  center?: React.ReactNode;
  /** 右侧：操作区 */
  right?: React.ReactNode;
}

export const TopBar = React.memo(function TopBar({ left, center, right, className, ...rest }: TopBarProps) {
  return (
    <header className={`ds-topbar${className ? ` ${className}` : ''}`} {...rest}>
      <div className="ds-topbar-left">{left}</div>
      {center && <div className="ds-topbar-center">{center}</div>}
      <div className="ds-topbar-right">{right}</div>
    </header>
  );
});

/* ---------- Tabs（§39：同一对象的不同视图，禁止代替全局导航） ---------- */
export interface DSTabsProps extends AntdTabsProps {}
export const Tabs = React.memo(function Tabs({ className, ...rest }: DSTabsProps) {
  return <AntdTabs className={`ds-tabs${className ? ` ${className}` : ''}`} {...rest} />;
});

/* ---------- Breadcrumb ---------- */
export interface DSBreadcrumbProps extends AntdBreadcrumbProps {}
export const Breadcrumb = React.memo(function Breadcrumb({ className, ...rest }: DSBreadcrumbProps) {
  return <AntdBreadcrumb className={`ds-breadcrumb${className ? ` ${className}` : ''}`} {...rest} />;
});