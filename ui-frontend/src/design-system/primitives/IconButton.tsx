/* ========================================
 * Design System V1 — IconButton
 *
 * 规范（§80/§110）：
 * - 必须有 aria-label（禁止只有 SVG）
 * - 视觉 icon 16–20px，点击区域 32–40px（antd 默认即可）
 * ======================================== */
import React from 'react';
import { Button as AntdButton, Tooltip, type ButtonProps as AntdButtonProps } from 'antd';
import { Icon, type IconName } from '../icons';

export interface IconButtonProps
  extends Omit<AntdButtonProps, 'icon' | 'type' | 'children'> {
  /** 图标名（Icon Registry 唯一来源） */
  icon: IconName;
  /** 无障碍标签（必填） */
  ariaLabel: string;
  /** 可选 Tooltip 文案 */
  tooltip?: string;
  iconSize?: number;
}

/** 统一图标按钮：Icon + aria-label + 可选 Tooltip。 */
export const IconButton = React.memo(function IconButton({
  icon,
  ariaLabel,
  tooltip,
  iconSize = 17,
  size = 'middle',
  ...rest
}: IconButtonProps) {
  const button = (
    <AntdButton
      type="text"
      shape="circle"
      size={size}
      aria-label={ariaLabel}
      className="ds-icon-btn"
      {...rest}
    >
      <Icon name={icon} size={iconSize} />
    </AntdButton>
  );
  if (tooltip) {
    return (
      <Tooltip title={tooltip}>
        {button}
      </Tooltip>
    );
  }
  return button;
});