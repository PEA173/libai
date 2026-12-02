/* ========================================
 * Design System V1 — Icon（统一图标出口）
 *
 * 用法：
 *   <Icon name="settings" size={18} strokeWidth={1.8} />
 *   <Icon name="check" tone="success" />
 *
 * 规范（§57）：24×24 viewBox / currentColor / round linecap+linejoin，
 * lucide-react 已满足，此处只做统一语义层（tone / size / strokeWidth）。
 * ======================================== */
import React from 'react';
import { iconRegistry } from './registry';
import { FILLED_ICON_GEOMETRY, type FilledIconKey, type FilledIconName } from './filled';
import { FilledIcon } from './FilledIcon';

/**
 * 图标名 = lucide 线框（注册表）∪ 实心（filled.ts）。
 *
 * 实心只在「一级入口」用（T-429：主功能实心 + 600 + 3px 竖条，子功能线框 + 400），
 * 名字带 'filled-' 前缀，所以不写第二张注册表也能一眼看出这一处该用哪一档。
 */
export type IconName = keyof typeof iconRegistry | FilledIconName;

const FILLED_PREFIX = 'filled-';

/** 名字 → 实心键；不是实心名就返回 null（同时兜住拼错的名字，不会画出空 svg） */
function toFilledKey(name: IconName): FilledIconKey | null {
  if (!name.startsWith(FILLED_PREFIX)) return null;
  const key = name.slice(FILLED_PREFIX.length);
  return key in FILLED_ICON_GEOMETRY ? (key as FilledIconKey) : null;
}

export type IconTone =
  | 'default'
  | 'secondary'
  | 'tertiary'
  | 'accent'
  | 'success'
  | 'warning'
  | 'error'
  | 'danger'
  | 'disabled';

export interface IconProps extends Omit<React.SVGProps<SVGSVGElement>, 'name' | 'ref'> {
  /** 注册表图标名（唯一来源，禁止直接 import lucide） */
  name: IconName;
  /** 像素尺寸（默认 18；图标视觉尺寸 ≠ 点击区域） */
  size?: number;
  strokeWidth?: number;
  /** 语义色阶；default = 继承 currentColor */
  tone?: IconTone;
}

const TONE_CLASS: Record<IconTone, string> = {
  default: '',
  secondary: 'ds-icon-secondary',
  tertiary: 'ds-icon-tertiary',
  accent: 'ds-icon-accent',
  success: 'ds-icon-success',
  warning: 'ds-icon-warning',
  error: 'ds-icon-error',
  danger: 'ds-icon-error',
  disabled: 'ds-icon-disabled',
};

/**
 * 统一图标组件。IconButton / 页面仅通过本组件取图标。
 */
export const Icon = React.memo(function Icon({
  name,
  size = 18,
  strokeWidth = 1.8,
  tone = 'default',
  className,
  ...rest
}: IconProps) {
  const filledKey = toFilledKey(name);
  if (filledKey) {
    // 实心图标的线宽由几何自带（改它只会让小尺寸糊），所以不把 strokeWidth 转交下去
    const filledTone = TONE_CLASS[tone];
    return (
      <FilledIcon
        {...rest}
        name={filledKey}
        size={size}
        className={filledTone ? `${filledTone} ${className || ''}`.trim() : className}
      />
    );
  }
  const Component = iconRegistry[name as keyof typeof iconRegistry];
  if (!Component) return null;
  const toneClass = TONE_CLASS[tone];
  return (
    <Component
      width={size}
      height={size}
      strokeWidth={strokeWidth}
      aria-hidden="true"
      focusable="false"
      className={toneClass ? `ds-icon ${toneClass} ${className || ''}` : `ds-icon ${className || ''}`}
      {...rest}
    />
  );
});

export { iconRegistry };