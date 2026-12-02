import React from 'react';
import { createPortal } from 'react-dom';
import { DS_Z } from '@/design-system/tokens/layers';

export type InputContextMenuAction =
  | 'undo'
  | 'redo'
  | 'cut'
  | 'copy'
  | 'paste'
  | 'delete'
  | 'select-all';

export interface InputContextMenuState {
  x: number;
  y: number;
  selectionStart: number;
  selectionEnd: number;
}

export interface InputContextMenuProps {
  menu: InputContextMenuState | null;
  isDark: boolean;
  onClose: () => void;
  onAction: (action: InputContextMenuAction) => void;
}

export const InputContextMenu: React.FC<InputContextMenuProps> = ({
  menu,
  isDark,
  onClose,
  onAction,
}) => {
  if (!menu) return null;

  return createPortal(
    <>
      <div
        aria-hidden="true"
        style={{ position: 'fixed', inset: 0, zIndex: DS_Z.inPanel, background: 'transparent' }}
        onMouseDown={(e) => {
          e.preventDefault();
          onClose();
        }}
        onContextMenu={(e) => {
          e.preventDefault();
          onClose();
        }}
      />
      <div
        role="menu"
        aria-label="AI 输入框编辑菜单"
        onMouseDown={(e) => e.preventDefault()}
        style={{
          position: 'fixed',
          left: menu.x,
          top: menu.y,
          zIndex: DS_Z.slashMenu,
          minWidth: 204,
          maxWidth: 260,
          padding: 5,
          border: '1px solid ' + (isDark ? 'var(--ds-border-inverse)' : 'var(--ds-border-default)'),
          borderRadius: 8,
          background: isDark ? 'var(--ds-bg-surface-elevated, var(--ds-bg-inverse))' : 'var(--ds-bg-surface)',
          color: 'var(--ds-text-primary)',
          boxShadow: 'var(--ds-shadow-floating)',
          fontSize: 13,
          lineHeight: 1.4,
          userSelect: 'none',
        }}
      >
        {([
          { action: 'undo', label: '撤销', shortcut: 'Ctrl+Z' },
          { action: 'redo', label: '重做', shortcut: 'Ctrl+Y' },
          { separator: true },
          { action: 'cut', label: '剪切', shortcut: 'Ctrl+X' },
          { action: 'copy', label: '复制', shortcut: 'Ctrl+C' },
          { action: 'paste', label: '粘贴', shortcut: 'Ctrl+V' },
          { action: 'delete', label: '删除', shortcut: 'Del' },
          { separator: true },
          { action: 'select-all', label: '全选', shortcut: 'Ctrl+A' },
        ] as const).map((item, index) => {
          if ('separator' in item) {
            return (
              <div
                key={'separator-' + index}
                role="separator"
                style={{
                  height: 1,
                  margin: '4px 3px',
                  background: isDark ? 'var(--ds-border-inverse)' : 'var(--ds-border-subtle)',
                }}
              />
            );
          }
          const needsSelection =
            item.action === 'cut' || item.action === 'copy' || item.action === 'delete';
          const disabled =
            needsSelection && menu.selectionStart === menu.selectionEnd;
          return (
            <button
              key={item.action}
              type="button"
              role="menuitem"
              disabled={disabled}
              onClick={() => {
                onAction(item.action);
              }}
              onMouseEnter={(e) => {
                if (!disabled) {
                  e.currentTarget.style.background = 'var(--ds-bg-surface-hover)';
                }
              }}
              onMouseLeave={(e) => {
                e.currentTarget.style.background = 'transparent';
              }}
              style={{
                display: 'flex',
                width: '100%',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 24,
                padding: '7px 9px',
                border: 0,
                borderRadius: 5,
                background: 'transparent',
                color: 'inherit',
                textAlign: 'left',
                font: 'inherit',
                cursor: disabled ? 'default' : 'pointer',
                opacity: disabled ? 0.42 : 1,
              }}
            >
              <span>{item.label}</span>
              <span style={{ opacity: 0.58, fontSize: 11, whiteSpace: 'nowrap' }}>
                {item.shortcut}
              </span>
            </button>
          );
        })}
      </div>
    </>,
    document.body,
  );
};
