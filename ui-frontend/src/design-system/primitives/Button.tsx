/* ========================================
 * Design System V1 — Button（全产品唯一按钮来源）
 *
 * 规范（§105-§109）：
 * - 一个页面最多 1 个 Primary；其余用 Secondary/Tertiary/Ghost/IconButton
 * - Press 反馈 = subtle scale 0.985（CSS，见 design-system/components.css）
 * - Loading 时文字保持布局稳定（antd 原生保证）
 *
 * variant → antd 映射：
 *   primary      type="primary"
 *   secondary    type="primary" ghost   （浅底 + 描边）
 *   tertiary     type="default"
 *   ghost        type="text"
 *   danger       语义危险（antd danger + 危险文案由调用方提供）
 * ======================================== */
import React from 'react';
import { Button as AntdButton, type ButtonProps as AntdButtonProps } from 'antd';

export type ButtonVariant = 'primary' | 'secondary' | 'tertiary' | 'ghost' | 'danger';

export interface ButtonProps extends Omit<AntdButtonProps, 'type' | 'variant'> {
  variant?: ButtonVariant;
}

const VARIANT_MAP: Record<ButtonVariant, { type?: AntdButtonProps['type']; danger?: boolean }> = {
  primary: { type: 'primary' },
  secondary: { type: 'default' },
  tertiary: { type: 'default' },
  ghost: { type: 'text' },
  danger: { type: 'primary', danger: true },
};

/** 统一 Button。新页面一律使用本组件，禁止页面私有 Button 样式。 */
export const Button = React.memo(function Button({
  variant = 'tertiary',
  className,
  ...rest
}: ButtonProps) {
  const mapped = VARIANT_MAP[variant];
  return (
    <AntdButton
      className={`ds-btn ds-btn-${variant}${className ? ` ${className}` : ''}`}
      {...mapped}
      {...rest}
    />
  );
});