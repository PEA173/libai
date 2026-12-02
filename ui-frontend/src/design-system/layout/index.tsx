/* ========================================
 * Design System V1 — Layout
 * AppShell（Sidebar + TopBar + Workspace）· SplitView · Stack
 * ======================================== */
import React from 'react';

/* ---------- AppShell（§13：全站唯一外壳，禁止页面自建 Sidebar/Header） ---------- */
export interface AppShellProps extends React.HTMLAttributes<HTMLDivElement> {
  sidebar?: React.ReactNode;
  topbar?: React.ReactNode;
  footer?: React.ReactNode;
  /** 编辑器等沉浸页可隐藏侧栏（Focus Mode） */
  sidebarVisible?: boolean;
}

export const AppShell = React.memo(function AppShell({
  sidebar,
  topbar,
  footer,
  sidebarVisible = true,
  className,
  children,
  ...rest
}: AppShellProps) {
  return (
    <div className={`ds-app-shell${className ? ` ${className}` : ''}`} {...rest}>
      {topbar}
      <div className="ds-app-shell-body">
        {sidebarVisible && sidebar}
        <main className="ds-workspace">{children}</main>
      </div>
      {footer}
    </div>
  );
});

/* ---------- SplitView（§33：List / Main / Inspector，支持折叠） ---------- */
export interface SplitPaneProps extends React.HTMLAttributes<HTMLDivElement> {
  /** 面板宽度（折叠时 0） */
  width?: number;
  collapsed?: boolean;
}

export const SplitPane = React.memo(function SplitPane({
  width = 280,
  collapsed = false,
  className,
  style,
  children,
  ...rest
}: SplitPaneProps) {
  return (
    <div
      className={`ds-split-pane${collapsed ? ' ds-split-pane-collapsed' : ''}${className ? ` ${className}` : ''}`}
      style={{ width: collapsed ? 0 : width, ...style }}
      {...rest}
    >
      {children}
    </div>
  );
});

export interface SplitViewProps extends React.HTMLAttributes<HTMLDivElement> {
  /** 三栏：list / main / inspector */
  list?: React.ReactNode;
  main: React.ReactNode;
  inspector?: React.ReactNode;
  listWidth?: number;
  inspectorWidth?: number;
  listCollapsed?: boolean;
  inspectorCollapsed?: boolean;
}

export const SplitView = React.memo(function SplitView({
  list,
  main,
  inspector,
  listWidth = 240,
  inspectorWidth = 320,
  listCollapsed = false,
  inspectorCollapsed = false,
  className,
  ...rest
}: SplitViewProps) {
  return (
    <div className={`ds-split-view${className ? ` ${className}` : ''}`} {...rest}>
      {list && (
        <SplitPane width={listWidth} collapsed={listCollapsed} className="ds-split-list">
          {list}
        </SplitPane>
      )}
      <div className="ds-split-main">{main}</div>
      {inspector && (
        <SplitPane width={inspectorWidth} collapsed={inspectorCollapsed} className="ds-split-inspector">
          {inspector}
        </SplitPane>
      )}
    </div>
  );
});

/* ---------- Stack（统一垂直节奏，间距来自 token） ---------- */
export interface StackProps extends React.HTMLAttributes<HTMLDivElement> {
  /** 间距：1=4px … 16=64px（§9） */
  gap?: 1 | 2 | 3 | 4 | 5 | 6 | 8 | 10 | 12 | 16;
  align?: 'start' | 'center' | 'end' | 'stretch';
}

export const Stack = React.memo(function Stack({ gap = 4, align = 'stretch', className, style, ...rest }: StackProps) {
  return (
    <div
      className={`ds-stack${className ? ` ${className}` : ''}`}
      style={{ gap: `var(--ds-space-${gap})`, alignItems: align === 'stretch' ? undefined : align, ...style }}
      {...rest}
    />
  );
});