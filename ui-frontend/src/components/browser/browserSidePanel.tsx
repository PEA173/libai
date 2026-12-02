/**
 * browserSidePanel.tsx — 内置浏览器左侧栏的「收起 / 展开」（T-341）
 *
 * 用户原话：常用网站、收藏、历史常驻占宽，网页区被挤窄了。所以默认**收起成一条窄条**，
 * 只留一个展开按钮；手动展开后记住，下次进浏览器仍然是展开的。
 *
 * 为什么状态住在 localStorage 而不是 useLayoutStore：这是「浏览器这一页的偏好」，
 * 不是整个壳的布局。放全局 store 会把其它视图的侧栏默认值一起改掉。
 *
 * 文案只从 plainCopy 出（BROWSER_SIDE_*），窄条上的字也一样。
 */
import type { CSSProperties, KeyboardEvent, ReactNode } from 'react';
import {
  BROWSER_SIDE_COLLAPSE,
  BROWSER_SIDE_COLLAPSED,
  BROWSER_SIDE_EXPAND,
  BROWSER_SIDE_PANEL_NAME,
} from '@/design-system/copy/plainCopy';

/** 展开态（用户手动展开过）记在这个键里；没有这个键 = 默认收起 */
export const BROWSER_SIDE_PANEL_KEY = 'lizuihaoshi-browser-side-open';
/** 收起态那条窄条的宽度：够放下一个 24px 按钮 + 上下留白 */
export const BROWSER_SIDE_RAIL_WIDTH = 34;

export function readBrowserSidePanelOpen(): boolean {
  try {
    return window.localStorage.getItem(BROWSER_SIDE_PANEL_KEY) === '1';
  } catch {
    // 隐私模式 / 配额满：读不到就按默认（收起）走，不炸整页
    return false;
  }
}

export function writeBrowserSidePanelOpen(open: boolean): void {
  try {
    window.localStorage.setItem(BROWSER_SIDE_PANEL_KEY, open ? '1' : '0');
  } catch {
    /* 写不进去时仅本次会话生效，不打扰用户 */
  }
}

/**
 * 展开 / 收起按钮。原生 <button> 本来就能被 Tab 聚焦、Enter/Space 触发，
 * 这里显式处理按键是为了在 jsdom（以及某些自绘焦点管理下）也成立，
 * 并且 preventDefault 掉原生 click，避免真浏览器里一次按键触发两回。
 */
export function BrowserSideToggleButton({
  open,
  onToggle,
  style,
}: {
  open: boolean;
  onToggle: () => void;
  style?: CSSProperties;
}): ReactNode {
  const label = open ? BROWSER_SIDE_COLLAPSE : BROWSER_SIDE_EXPAND;
  const handleKeyDown = (e: KeyboardEvent<HTMLButtonElement>) => {
    if (e.key === 'Enter' || e.key === ' ' || e.key === 'Spacebar') {
      e.preventDefault();
      onToggle();
    }
  };
  return (
    <button
      type="button"
      data-testid={open ? 'browser-side-collapse' : 'browser-side-expand'}
      aria-label={label}
      aria-expanded={open}
      title={label}
      onClick={onToggle}
      onKeyDown={handleKeyDown}
      style={{
        border: 0,
        background: 'transparent',
        cursor: 'pointer',
        color: 'var(--ds-text-secondary)',
        fontSize: 12,
        lineHeight: 1,
        padding: 6,
        borderRadius: 6,
        ...style,
      }}
    >
      {open ? '«' : '»'}
    </button>
  );
}

/** 收起态：一条窄条 + 展开按钮（不渲染常用网站 / 收藏 / 历史，宽度还给网页） */
export function BrowserSideRail({ onExpand }: { onExpand: () => void }): ReactNode {
  return (
    <aside
      className="ds-side-bar"
      data-testid="browser-side-rail"
      aria-label={BROWSER_SIDE_COLLAPSED}
      style={{
        width: BROWSER_SIDE_RAIL_WIDTH,
        flex: 'none',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        gap: 8,
        paddingTop: 6,
        borderRight: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)',
        overflow: 'hidden',
      }}
    >
      <BrowserSideToggleButton open={false} onToggle={onExpand} />
      <span
        aria-hidden
        style={{
          fontSize: 11,
          color: 'var(--ds-text-tertiary)',
          writingMode: 'vertical-rl',
          letterSpacing: 2,
          userSelect: 'none',
        }}
      >
        {BROWSER_SIDE_PANEL_NAME}
      </span>
    </aside>
  );
}
