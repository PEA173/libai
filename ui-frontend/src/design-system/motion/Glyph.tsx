/* ========================================
 * Design System V2 — MotionGlyph（过程式 SVG 状态动画）
 *
 * 用法：
 *   <MotionGlyph name="thinking" size={56} />
 *   <MotionGlyph name="success" loop={false} />
 *
 * 命名说明：本组件为「轻量过程式 SVG + CSS 关键帧」动画，
 * 不是 Lottie（未引入 lottie-web 运行时）。任务书红线：
 * 「真正 Lottie 才使用 Lottie」——故命名 MotionGlyph，
 * 仅当接入真实 .lottie JSON 渲染器时才有资格叫 Lottie。
 *
 * 规范（§58/§81）：动画名唯一来源 = registry.ts；
 * 懒加载（仅渲染时播放）、非可见暂停由调用方控制；
 * prefers-reduced-motion 下自动降级为静态终态。
 * ======================================== */
import React from 'react';
import { glyphRegistry, type GlyphName } from './registry';

export interface GlyphProps {
  name: GlyphName;
  size?: number;
  loop?: boolean;
  /** 预留：未来接入真实 Lottie JSON 时作为 autoplay */
  autoplay?: boolean;
  className?: string;
  onEnded?: () => void;
}

/** 各动画的过程式 SVG 节点（关键帧定义见 ./glyph.css） */
const GlyphGlyph: Record<GlyphName, React.ReactNode> = {
  loading: (
    <svg viewBox="0 0 48 48" width="100%" height="100%">
      <circle cx="24" cy="24" r="19" fill="none" stroke="var(--ds-border)" strokeWidth="3.5" />
      <circle
        className="ds-lt-arc"
        cx="24" cy="24" r="19" fill="none"
        stroke="var(--ds-accent)" strokeWidth="3.5"
        strokeLinecap="round"
        strokeDasharray="90 30"
      />
    </svg>
  ),
  success: (
    <svg viewBox="0 0 48 48" width="100%" height="100%">
      <circle className="ds-lt-pop" cx="24" cy="24" r="19" fill="var(--ds-success-soft)" stroke="var(--ds-success)" strokeWidth="2.5" />
      <path className="ds-lt-draw" d="M15.5 24.5 L21.5 30.5 L32.5 18.5" fill="none" stroke="var(--ds-success)" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  error: (
    <svg viewBox="0 0 48 48" width="100%" height="100%">
      <circle className="ds-lt-pop" cx="24" cy="24" r="19" fill="var(--ds-error-soft)" stroke="var(--ds-error)" strokeWidth="2.5" />
      <path className="ds-lt-draw" d="M18 18 L30 30 M30 18 L18 30" fill="none" stroke="var(--ds-error)" strokeWidth="3.5" strokeLinecap="round" />
    </svg>
  ),
  warning: (
    <svg viewBox="0 0 48 48" width="100%" height="100%">
      <path className="ds-lt-pop" d="M24 7 L43 38.5 H5 Z" fill="var(--ds-warning-soft)" stroke="var(--ds-warning)" strokeWidth="2.5" strokeLinejoin="round" />
      <line className="ds-lt-draw" x1="24" y1="18" x2="24" y2="28" stroke="var(--ds-warning)" strokeWidth="3" strokeLinecap="round" />
      <circle className="ds-lt-draw" cx="24" cy="33.5" r="1.6" fill="var(--ds-warning)" />
    </svg>
  ),
  thinking: (
    <svg viewBox="0 0 48 48" width="100%" height="100%">
      <circle className="ds-lt-dot" cx="14" cy="26" r="4" fill="var(--ds-accent)" />
      <circle className="ds-lt-dot ds-lt-dot-2" cx="24" cy="26" r="4" fill="var(--ds-accent)" />
      <circle className="ds-lt-dot ds-lt-dot-3" cx="34" cy="26" r="4" fill="var(--ds-accent)" />
    </svg>
  ),
  generating: (
    <svg viewBox="0 0 48 48" width="100%" height="100%">
      <circle className="ds-lt-orbit ds-lt-orbit-1" cx="24" cy="24" r="15" fill="none" stroke="var(--ds-accent)" strokeWidth="1.5" strokeDasharray="4 6" strokeLinecap="round" />
      <circle className="ds-lt-orbit ds-lt-orbit-2" cx="24" cy="24" r="8" fill="none" stroke="var(--ds-success)" strokeWidth="1.5" strokeDasharray="3 5" strokeLinecap="round" />
      <circle className="ds-lt-spark" cx="24" cy="24" r="3" fill="var(--ds-accent)" />
      <circle className="ds-lt-spark ds-lt-spark-2" cx="39" cy="24" r="2.2" fill="var(--ds-success)" />
      <circle className="ds-lt-spark ds-lt-spark-3" cx="9" cy="24" r="2.2" fill="var(--ds-warning)" />
    </svg>
  ),
  sync: (
    <svg viewBox="0 0 48 48" width="100%" height="100%">
      <path className="ds-lt-rotate" d="M36 24 a12 12 0 1 1 -3.5 -8.5" fill="none" stroke="var(--ds-accent)" strokeWidth="3.5" strokeLinecap="round" />
      <path className="ds-lt-arrow" d="M36 8.5 V15.5 H29" fill="none" stroke="var(--ds-accent)" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  saved: (
    <svg viewBox="0 0 48 48" width="100%" height="100%">
      <rect className="ds-lt-pop" x="10" y="7" width="24" height="32" rx="5" fill="var(--ds-success-soft)" stroke="var(--ds-success)" strokeWidth="2.5" />
      <path className="ds-lt-draw" d="M17 23 L23 29 L33 17" fill="none" stroke="var(--ds-success)" strokeWidth="3.2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  unsaved: (
    <svg viewBox="0 0 48 48" width="100%" height="100%">
      <circle className="ds-lt-pulse" cx="24" cy="24" r="12" fill="var(--ds-warning-soft)" stroke="var(--ds-warning)" strokeWidth="2.5" />
      <circle cx="24" cy="24" r="3.5" fill="var(--ds-warning)" />
    </svg>
  ),
  empty: (
    <svg viewBox="0 0 48 48" width="100%" height="100%">
      <g className="ds-lt-float">
        <path d="M12 16 h24 l4 6 v18 a2 2 0 0 1 -2 2 H10 a2 2 0 0 1 -2 -2 V22 Z" fill="var(--ds-canvas-tertiary)" stroke="var(--ds-text-tertiary)" strokeWidth="2" strokeLinejoin="round" />
        <path d="M12 22 h24" stroke="var(--ds-text-tertiary)" strokeWidth="2" />
        <circle cx="24" cy="30" r="3" fill="var(--ds-text-tertiary)" opacity="0.5" />
      </g>
    </svg>
  ),
  offline: (
    <svg viewBox="0 0 48 48" width="100%" height="100%">
      <g className="ds-lt-pulse">
        <path d="M12 30 a9 9 0 0 1 1.5 -17.8 A11 11 0 0 1 34 16.4 7.5 7.5 0 0 1 36 30 Z" fill="var(--ds-canvas-tertiary)" stroke="var(--ds-text-tertiary)" strokeWidth="2" strokeLinejoin="round" />
        <line x1="14" y1="34" x2="34" y2="34" stroke="var(--ds-text-tertiary)" strokeWidth="2.5" strokeLinecap="round" />
      </g>
    </svg>
  ),
};

/**
 * 统一状态动画组件（过程式 SVG 实现；API 语义对齐 Lottie：name/loop/size）。
 */
export const MotionGlyph = React.memo(function MotionGlyph({
  name,
  size = 48,
  loop = glyphRegistry[name]?.loopByDefault ?? true,
  className,
}: GlyphProps) {
  const meta = glyphRegistry[name];
  return (
    <div
      role="img"
      aria-label={meta?.label ?? name}
      className={`ds-lottie ds-lottie-${name}${loop ? ' ds-lottie-loop' : ' ds-lottie-once'}${className ? ` ${className}` : ''}`}
      style={{ width: size, height: size }}
    >
      {GlyphGlyph[name] ?? null}
    </div>
  );
});

export type { GlyphName };