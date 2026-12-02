import React from 'react';
import { DS_Z } from '@/design-system/tokens/layers';
import { SCROLL_TO_LATEST } from '@/design-system/copy/plainCopy';

/**
 * 「滚动到最新消息」（T-348）。
 *
 * 用户原话：这颗小圆钮「浮在对话区右上角，压住消息内容，还和顶栏图标混在一起」。
 * 所以位置固定成聊天软件的常规位置 —— **对话区底部、输入框上方居中**（底 16px），
 * 而不是窗口右上角。它挂在对话容器内部（position:absolute 相对那个容器），
 * 不参与消息滚动，也不会被消息容器裁掉。
 *
 * 滚到最底部时按钮不消失于 DOM，而是淡出并让出点击（data-visible="false"）：
 * 这样不会在滚动过程中反复挂载/卸载，也不会闪。
 */
export interface ScrollToLatestButtonProps {
  /** 是否显示（离底部还远时为 true） */
  visible: boolean;
  onClick: () => void;
  testId?: string;
}

export const SCROLL_TO_LATEST_BOTTOM = 16;

export const ScrollToLatestButton: React.FC<ScrollToLatestButtonProps> = ({
  visible,
  onClick,
  testId = 'ai-scroll-latest',
}) => (
  <button
    type="button"
    className="ai-scroll-bottom-btn"
    data-testid={testId}
    data-visible={visible ? 'true' : 'false'}
    tabIndex={visible ? 0 : -1}
    aria-hidden={visible ? undefined : true}
    aria-label={SCROLL_TO_LATEST}
    title={SCROLL_TO_LATEST}
    onClick={onClick}
    style={{
      position: 'absolute',
      left: '50%',
      bottom: SCROLL_TO_LATEST_BOTTOM,
      transform: 'translateX(-50%)',
      zIndex: DS_Z.panel,
      opacity: visible ? 0.9 : 0,
      pointerEvents: visible ? 'auto' : 'none',
      transition: 'opacity 0.18s ease, background 0.18s ease, color 0.18s ease',
    }}
  >
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <polyline points="6 9 12 15 18 9" />
    </svg>
  </button>
);

export default ScrollToLatestButton;
