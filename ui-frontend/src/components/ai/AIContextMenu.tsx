import React from 'react';
import { createPortal } from 'react-dom';
import { DS_Z } from '@/design-system/tokens/layers';

export interface AIContextMenuProps {
  contextMenu: { visible: boolean; x: number; y: number; msgId: string } | null;
  isDark: boolean;
  onClose: () => void;
  onAction: (action: string, msgId: string) => void;
}

export const AIContextMenu: React.FC<AIContextMenuProps> = ({
  contextMenu,
  isDark,
  onClose,
  onAction,
}) => {
  if (!contextMenu?.visible) return null;

  const MENU_W = 176;
  const MENU_H = 156;
  const left = typeof window !== 'undefined'
    ? Math.max(8, Math.min(contextMenu.x, window.innerWidth - MENU_W - 8))
    : contextMenu.x;
  const top = typeof window !== 'undefined'
    ? Math.max(8, Math.min(contextMenu.y, window.innerHeight - MENU_H - 8))
    : contextMenu.y;

  return createPortal(
    <>
      {/* 透明遮罩，点击关闭菜单 */}
      <div
        style={{ position: 'fixed', top: 0, left: 0, right: 0, bottom: 0, zIndex: DS_Z.topmostBackdrop }}
        onClick={onClose}
        onContextMenu={(e) => { e.preventDefault(); e.stopPropagation(); onClose(); }}
      />
      {/* 菜单（经 Portal 挂至 body，避免父级 .ai-panel transform 导致 fixed 坐标偏移） */}
      <div
        role="menu"
        style={{
          position: 'fixed',
          left,
          top,
          zIndex: DS_Z.topmost,
          background: isDark ? 'var(--ds-bg-surface-elevated, var(--ds-bg-inverse))' : 'var(--ds-bg-surface)',
          borderRadius: 8,
          boxShadow: 'var(--ds-shadow-modal)',
          border: `1px solid ${isDark ? 'var(--ds-border-inverse)' : 'var(--ds-border-default)'}`,
          padding: '4px 0',
          minWidth: 160,
          fontSize: 13,
        }}
        onContextMenu={(e) => { e.preventDefault(); e.stopPropagation(); }}
      >
        {[
          { action: 'copy', label: '📋 复制' },
          { action: 'quote', label: '💬 引用' },
          { action: 'refute', label: '⚔️ 用 AI 反驳…' },
          { action: 'continue', label: '✍️ 续写展开…' },
        ].map((item) => (
          <div
            key={item.action}
            role="menuitem"
            style={{
              padding: '6px 16px',
              cursor: 'pointer',
              color: 'var(--ds-text-primary)',
            }}
            onMouseEnter={(e) => {
              e.currentTarget.style.background = 'var(--ds-bg-surface-hover)';
            }}
            onMouseLeave={(e) => {
              e.currentTarget.style.background = 'transparent';
            }}
            onClick={() => onAction(item.action, contextMenu.msgId)}
          >
            {item.label}
          </div>
        ))}
      </div>
    </>,
    document.body,
  );
};
