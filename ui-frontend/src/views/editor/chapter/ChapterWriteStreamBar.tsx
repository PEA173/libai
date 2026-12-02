import React from 'react';
import { Button } from 'antd';
import { DS_Z } from '@/design-system/tokens/layers';
import type { ThemeColors } from '../editorTypes';

export interface WriteStreamState {
  active: boolean;
  words: number;
  finishedLabel: string | null;
  canResume?: boolean;
  canUndo?: boolean;
}

interface ChapterWriteStreamBarProps {
  writeStreamState: WriteStreamState;
  theme: ThemeColors;
  onStop: () => void;
  onResume?: () => void;
  onUndo?: () => void;
}

export const ChapterWriteStreamBar: React.FC<ChapterWriteStreamBarProps> = React.memo(({
  writeStreamState,
  theme,
  onStop,
  onResume,
  onUndo,
}) => {
  if (!writeStreamState.active && !writeStreamState.finishedLabel) {
    return null;
  }

  return (
    <div
      style={{
        position: 'absolute',
        top: 8,
        right: 16,
        zIndex: DS_Z.fab,
        display: 'flex',
        alignItems: 'center',
        gap: 10,
        padding: '6px 12px',
        borderRadius: 8,
        background: 'var(--ds-surface-elevated, var(--ds-surface))',
        border: `1px solid ${theme.border}`,
        boxShadow: 'var(--ds-shadow-md)',
        fontSize: 12,
        maxWidth: '70%',
      }}
    >
      {writeStreamState.active ? (
        <>
          <span
            style={{
              display: 'inline-block',
              width: 7,
              height: 7,
              borderRadius: '50%',
              background: theme.accent,
              animation: 'aiPulse 1s infinite',
            }}
          />
          <span style={{ color: theme.textPrimary }}>
            AI 正在续写…已插入 {writeStreamState.words} 字
          </span>
          <Button size="small" danger onClick={onStop}>
            停止
          </Button>
        </>
      ) : (
        <>
          <span style={{ color: theme.textSecondary }}>
            {writeStreamState.finishedLabel}
          </span>
          {writeStreamState.canResume && onResume && (
            <Button size="small" type="primary" onClick={onResume}>
              从断点继续续写
            </Button>
          )}
          {writeStreamState.canUndo && onUndo && (
            <Button size="small" onClick={onUndo}>
              撤销本次续写
            </Button>
          )}
        </>
      )}
    </div>
  );
});

ChapterWriteStreamBar.displayName = 'ChapterWriteStreamBar';
