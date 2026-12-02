import React from 'react';
import { createPortal } from 'react-dom';
import { DS_Z } from '@/design-system/tokens/layers';

export interface SlashOption {
  key: string;
  label: string;
  desc: string;
  icon: React.ReactNode;
  action: () => void;
}

export interface CopilotSlashMenuProps {
  show: boolean;
  menuPos: { top: number; left: number; width: number } | null;
  options: SlashOption[];
  selectedIndex: number;
  onSelectIndex: (idx: number) => void;
}

export const CopilotSlashMenu: React.FC<CopilotSlashMenuProps> = ({
  show,
  menuPos,
  options,
  selectedIndex,
  onSelectIndex,
}) => {
  if (!show || !menuPos || options.length === 0) return null;

  return createPortal(
    <div
      style={{
        position: 'fixed',
        bottom: window.innerHeight - menuPos.top + 6,
        left: menuPos.left,
        width: Math.min(menuPos.width, 360),
        zIndex: DS_Z.slashMenu,
        background: 'var(--ds-surface)',
        border: '1px solid var(--ds-border)',
        borderRadius: 8,
        boxShadow: 'var(--ds-shadow-lg)',
        overflow: 'hidden',
        maxHeight: 280,
        display: 'flex',
        flexDirection: 'column',
      }}
    >
      <div
        style={{
          padding: '6px 10px',
          fontSize: 11,
          fontWeight: 600,
          color: 'var(--ds-text-secondary)',
          borderBottom: '1px solid var(--ds-border)',
          display: 'flex',
          justifyContent: 'space-between',
        }}
      >
        <span>⚡ 快捷指令</span>
        <span style={{ fontWeight: 400, opacity: 0.7 }}>↑↓ 导航 · Enter 采纳 · Esc 关闭</span>
      </div>
      <div style={{ overflowY: 'auto', flex: 1, padding: 4 }}>
        {options.map((opt, idx) => (
          <div
            key={opt.key}
            onMouseEnter={() => onSelectIndex(idx)}
            onClick={opt.action}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 8,
              padding: '6px 8px',
              borderRadius: 6,
              cursor: 'pointer',
              background: idx === selectedIndex ? 'var(--ds-accent-soft)' : 'transparent',
            }}
          >
            <span style={{ fontSize: 14 }}>{opt.icon}</span>
            <div style={{ display: 'flex', flexDirection: 'column', minWidth: 0, flex: 1 }}>
              <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                {opt.label}
              </span>
              <span
                style={{
                  fontSize: 11,
                  color: 'var(--ds-text-secondary)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {opt.desc}
              </span>
            </div>
          </div>
        ))}
      </div>
    </div>,
    document.body
  );
};
