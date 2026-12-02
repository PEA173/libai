import React from 'react';
import { DS_Z } from '@/design-system/tokens/layers';

export interface CrossSessionMatchItem {
  sessionId: string;
  sessionTitle: string;
  messageId: string | number;
  snippet: string;
  sender: string;
}

export interface CrossSessionSearchDropdownProps {
  isDark: boolean;
  matches: CrossSessionMatchItem[];
  onSelectMatch: (sessionId: string, messageId: string | number) => void;
}

export const CrossSessionSearchDropdown: React.FC<CrossSessionSearchDropdownProps> = ({
  isDark,
  matches,
  onSelectMatch,
}) => {
  return (
    <div
      style={{
        position: 'relative',
        margin: '0 12px 8px',
        maxHeight: 220,
        overflowY: 'auto',
        background: isDark ? 'var(--ds-chat-list-selected-bg-dark)' : 'var(--ds-bg-surface)',
        border: `1px solid ${isDark ? 'var(--ds-border-inverse)' : 'var(--ds-border-default)'}`,
        borderRadius: 8,
        boxShadow: 'var(--ds-shadow-floating)',
        zIndex: DS_Z.modal,
        padding: 8,
      }}
    >
      <div style={{ fontSize: 11, color: isDark ? 'var(--ds-text-tertiary)' : 'var(--ds-text-secondary)', marginBottom: 6, fontWeight: 600 }}>
        跨历史会话检索结果 ({matches.length} 条)
      </div>
      {matches.length === 0 ? (
        <div style={{ padding: 12, textAlign: 'center', fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
          未在任何历史会话中找到相关内容
        </div>
      ) : (
        matches.map((m, idx) => (
          <div
            key={`${m.sessionId}-${m.messageId}-${idx}`}
            onClick={() => onSelectMatch(m.sessionId, m.messageId)}
            style={{
              padding: '6px 8px',
              borderRadius: 6,
              cursor: 'pointer',
              fontSize: 12,
              borderBottom: `1px solid ${isDark ? 'var(--ds-border-inverse)' : 'var(--ds-border-subtle)'}`,
            }}
            onMouseEnter={(e) => (e.currentTarget.style.background = isDark ? 'var(--ds-chat-list-row-hover-bg-dark)' : 'var(--ds-chat-list-row-hover-bg)')}
            onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 2 }}>
              <span style={{ fontWeight: 600, color: 'var(--ds-interactive-text)' }}>{m.sessionTitle}</span>
              <span style={{ fontSize: 10, color: 'var(--ds-text-tertiary)' }}>{m.sender === 'user' ? '作者' : 'AI'}</span>
            </div>
            <div style={{ color: isDark ? 'var(--ds-text-secondary)' : 'var(--ds-text-primary)', lineHeight: 1.4, fontSize: 11 }}>
              {m.snippet}
            </div>
          </div>
        ))
      )}
    </div>
  );
};
