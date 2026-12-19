/* ========================================
 * Design System V1 — Input / Textarea / Select / Switch / Checkbox / Slider / Separator
 * antd 为唯一底层控件库，此处统一语义出口（后续可整体替换实现而不动页面）
 *
 * P2 控件统一规则（2026-12-18 成文，源 §2「胶囊只给选择」）：
 *  1. 胶囊（pill/segmented）只给「选择」：页签、分段、筛选、标签——选中态是唯一强调。
 *  2. 动作按钮用圆角矩形：每页一个实心主按钮，其余描边/幽灵/图标按钮（P0-3）。
 *  3. Switch 只给即时生效的二值设置；需要点「保存」才生效的二值用 Checkbox。
 *  4. 多选一且选项 ≤4 且短：Segmented；选项多/长/需搜索：Select。
 *  5. Slider 只给连续量（压暗/柔焦等），必须显示当前数值，热区不小于 24px 高。
 *  6. 同一行控件同高（工具栏 28px、表单 32px），字号走四档令牌（正文/辅助）。
 * 新页面按此选控件；存量页面逐页对齐（设置页先行），不在本文件做运行时强制。
 * ======================================== */
import React from 'react';
import {
  Input as AntdInput,
  Select as AntdSelect,
  Switch as AntdSwitch,
  Checkbox as AntdCheckbox,
  Slider as AntdSlider,
  type InputProps as AntdInputProps,
  type SelectProps as AntdSelectProps,
  type SwitchProps as AntdSwitchProps,
  type CheckboxProps as AntdCheckboxProps,
} from 'antd';

/* ---------- Input ---------- */
export interface DSInputProps extends AntdInputProps {}
export const Input = React.memo(function Input({ className, ...rest }: DSInputProps) {
  return <AntdInput className={`ds-input${className ? ` ${className}` : ''}`} {...rest} />;
});

/* ---------- Textarea ---------- */
export type DSTextareaProps = React.ComponentProps<typeof AntdInput.TextArea>;
export const Textarea = React.memo(function Textarea({ className, ...rest }: DSTextareaProps) {
  return <AntdInput.TextArea className={`ds-textarea${className ? ` ${className}` : ''}`} {...rest} />;
});

/* ---------- Select ---------- */
export interface DSSelectProps<ValueType = any> extends AntdSelectProps<ValueType> {}
export function Select<ValueType = any>({ className, ...rest }: DSSelectProps<ValueType>) {
  return <AntdSelect<ValueType> className={`ds-select${className ? ` ${className}` : ''}`} {...rest} />;
}

/* ---------- Switch ---------- */
export interface DSSwitchProps extends AntdSwitchProps {}
export const Switch = React.memo(function Switch({ className, ...rest }: DSSwitchProps) {
  return <AntdSwitch className={`ds-switch${className ? ` ${className}` : ''}`} {...rest} />;
});

/* ---------- Checkbox ---------- */
export interface DSCheckboxProps extends AntdCheckboxProps {}
export const Checkbox = React.memo(function Checkbox({ className, ...rest }: DSCheckboxProps) {
  return <AntdCheckbox className={`ds-checkbox${className ? ` ${className}` : ''}`} {...rest} />;
});

/* ---------- Slider ---------- */
export type DSSliderProps = React.ComponentProps<typeof AntdSlider> & { className?: string };
export const Slider = React.memo(function Slider({ className, ...rest }: DSSliderProps) {
  return <AntdSlider className={`ds-slider${className ? ` ${className}` : ''}`} {...rest} />;
});

/* ---------- Separator ---------- */
export interface DSSeparatorProps extends React.HTMLAttributes<HTMLDivElement> {
  /** vertical = 两个 icon/按钮之间；默认水平 */
  orientation?: 'horizontal' | 'vertical';
}
export const Separator = React.memo(function Separator({
  orientation = 'horizontal',
  className,
  ...rest
}: DSSeparatorProps) {
  return (
    <div
      role="separator"
      aria-orientation={orientation}
      className={`ds-separator ds-separator-${orientation}${className ? ` ${className}` : ''}`}
      {...rest}
    />
  );
});