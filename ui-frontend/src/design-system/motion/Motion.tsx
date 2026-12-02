/* ========================================
 * Design System V1 — Motion（空间语义动画组件）
 *
 * 用法：
 *   <Motion kind="scale-in" delay={80}>...</Motion>
 *   <Motion kind="slide-in-right" as="div" className="..."/>
 *
 * 规范（§59/§78）：动画必须表达空间关系，easing/timing 一律来自
 * tokens/motion.css；禁止页面私有随机 transition。
 * ======================================== */
import React from 'react';
import { useReducedMotion } from './useReducedMotion';

export type MotionKind =
  | 'fade-in'
  | 'scale-in'
  | 'slide-in-right'
  | 'slide-in-up'
  | 'slide-in-down'
  | 'glide-in';

const KIND_CLASS: Record<MotionKind, string> = {
  'fade-in': 'ds-anim-fade-in',
  'scale-in': 'ds-anim-scale-in',
  'slide-in-right': 'ds-anim-slide-in-right',
  'slide-in-up': 'ds-anim-slide-in-up',
  'slide-in-down': 'ds-anim-slide-in-down',
  'glide-in': 'ds-anim-glide-in',
};

export interface MotionProps {
  kind?: MotionKind;
  /** 延迟 ms（默认 0；reduced-motion 下强制 0） */
  delay?: number;
  as?: keyof React.JSX.IntrinsicElements;
  className?: string;
  children?: React.ReactNode;
  style?: React.CSSProperties;
}

/**
 * 空间语义动画容器。
 * 右侧面板 → slide-in-right；Dialog → scale-in；Toast/Popover → glide-in；
 * 禁止所有东西统一 fade（§78）。
 */
export const Motion = React.memo(function Motion({
  kind = 'fade-in',
  delay = 0,
  as = 'div',
  className,
  children,
  style,
}: MotionProps) {
  const reduced = useReducedMotion();
  const Tag = as as React.ElementType;
  return (
    <Tag
      className={`${KIND_CLASS[kind]}${className ? ` ${className}` : ''}`}
      style={{ animationDelay: reduced ? '0ms' : `${delay}ms`, ...style }}
    >
      {children}
    </Tag>
  );
});

export { useReducedMotion };