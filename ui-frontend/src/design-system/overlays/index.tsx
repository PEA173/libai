/* ========================================
 * Design System V1 — Overlays
 * Dialog（确认/创建/危险操作）· Sheet（辅助信息/Inspector/AI）· Popover · Tooltip
 * z-index 一律来自 tokens（Modal 1002 / Drawer 1001），禁止野值
 * ======================================== */
import React from 'react';
import {
  Modal as AntdModal,
  Drawer as AntdDrawer,
  Popover as AntdPopover,
  Tooltip as AntdTooltip,
} from 'antd';
import type {
  ModalProps as AntdModalProps,
  DrawerProps as AntdDrawerProps,
  PopoverProps as AntdPopoverProps,
  TooltipProps as AntdTooltipProps,
} from 'antd';
import { DS_Z } from '../tokens/layers';

/* ---------- Dialog（§36：只用于确认/创建/危险操作/短流程） ---------- */
export interface DialogProps extends AntdModalProps {
  /** 危险操作：明确范围与后果，见 §139 */
  dangerous?: boolean;
}
export const Dialog = React.memo(function Dialog({
  dangerous,
  centered = true,
  zIndex = DS_Z.modal,
  className,
  ...rest
}: DialogProps) {
  return (
    <AntdModal
      centered={centered}
      zIndex={zIndex}
      className={`ds-dialog${dangerous ? ' ds-dialog-danger' : ''}${className ? ` ${className}` : ''}`}
      {...rest}
    />
  );
});

/* ---------- Sheet（§35：辅助信息 / 临时 Inspector / AI 上下文） ---------- */
export interface SheetProps extends AntdDrawerProps {}
export const Sheet = React.memo(function Sheet({
  zIndex = DS_Z.drawer,
  className,
  ...rest
}: SheetProps) {
  return <AntdDrawer zIndex={zIndex} className={`ds-sheet${className ? ` ${className}` : ''}`} {...rest} />;
});

/* ---------- Popover（§37：从触发位置附近自然出现） ---------- */
export interface DSPopoverProps extends AntdPopoverProps {}
export const Popover = React.memo(function Popover({ className, ...rest }: DSPopoverProps) {
  return <AntdPopover className={`ds-popover${className ? ` ${className}` : ''}`} {...rest} />;
});

/* ---------- Tooltip（键盘焦点同样可达） ---------- */
export interface DSTooltipProps extends AntdTooltipProps {}
export const Tooltip = React.memo(function Tooltip({ className, ...rest }: DSTooltipProps) {
  return <AntdTooltip className={`ds-tooltip${className ? ` ${className}` : ''}`} {...rest} />;
});