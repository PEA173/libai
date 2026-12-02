/* ========================================
 * Design System V3 — Layer 3/3：component（组件层）
 * 与 component.css 逐项同值；暗色无需覆盖——引用链最终落到 alias 的暗色映射。
 * ======================================== */

export const dsComponent = {
  'button-primary-bg': 'var(--ds-interactive-bg)',
  'button-primary-bg-hover': 'var(--ds-interactive-bg-hover)',
  'button-primary-bg-pressed': 'var(--ds-interactive-bg-pressed)',
  'button-primary-text': 'var(--ds-text-on-brand)',
  'button-primary-border': 'var(--ds-interactive-bg)',
  'button-secondary-bg': 'var(--ds-bg-surface)',
  'button-secondary-bg-hover': 'var(--ds-bg-surface-hover)',
  'button-secondary-text': 'var(--ds-text-primary)',
  'button-secondary-border': 'var(--ds-border-default)',
  'button-ghost-bg-hover': 'var(--ds-bg-surface-hover)',
  'button-ghost-text': 'var(--ds-text-secondary)',
  'button-danger-bg': 'var(--ds-status-error-fg)',
  'button-danger-text': 'var(--ds-text-on-brand)',
  'button-disabled-bg': 'var(--ds-bg-surface)',
  'button-disabled-text': 'var(--ds-text-disabled)',
  'card-bg': 'var(--ds-bg-surface)',
  'card-bg-hover': 'var(--ds-bg-surface-hover)',
  'card-border': 'var(--ds-border-default)',
  'card-title-text': 'var(--ds-text-primary)',
  'card-body-text': 'var(--ds-text-secondary)',
  'input-bg': 'var(--ds-bg-surface)',
  'input-border': 'var(--ds-border-default)',
  'input-border-hover': 'var(--ds-border-strong)',
  'input-border-focus': 'var(--ds-interactive-bg)',
  'input-text': 'var(--ds-text-primary)',
  'input-placeholder-text': 'var(--ds-text-tertiary)',
  'input-bg-disabled': 'var(--ds-bg-canvas-secondary)',
  'input-ring-focus': 'var(--ds-focus-ring)',
  'table-header-bg': 'var(--ds-bg-canvas-secondary)',
  'table-header-text': 'var(--ds-text-secondary)',
  'table-row-bg': 'var(--ds-bg-surface)',
  'table-row-bg-hover': 'var(--ds-bg-surface-hover)',
  'table-row-bg-selected': 'var(--ds-bg-surface-selected)',
  'table-border': 'var(--ds-border-subtle)',
  'table-cell-text': 'var(--ds-text-primary)',
} as const;

export type DsComponentKey = keyof typeof dsComponent;
