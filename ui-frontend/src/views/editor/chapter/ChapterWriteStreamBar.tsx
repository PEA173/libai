import React from 'react';
import { Button } from 'antd';
import type { ThemeColors } from '../editorTypes';
import type { PendingWrite } from '../hooks/useWriteStream';

export interface WriteStreamState {
  active: boolean;
  words: number;
  finishedLabel: string | null;
  canResume?: boolean;
  canUndo?: boolean;
  /** 隔离预览文本（流式期间/待采纳时展示，未写入正文） */
  previewText?: string;
  /** 待采纳的未过门禁/未审计文本 */
  pending?: PendingWrite | null;
  elapsedSeconds?: number;
  queueNote?: string;
}

interface ChapterWriteStreamBarProps {
  writeStreamState: WriteStreamState;
  theme: ThemeColors;
  onStop: () => void;
  onResume?: () => void;
  onUndo?: () => void;
  onAdopt?: () => void;
  onDiscard?: () => void;
}

/**
 * AI 续写状态条（门禁隔离口径）：
 * 固定在工具栏下方整行展示（和抽取设定进度条同一样式），不浮在正文上、
 * 不压标题正文；流式文本只在隔离预览区滚动，正文不插入、不自动保存；
 * 未过门禁/停止/中断 → 待采纳区明示原因，作者确认采纳才写入正文。
 */
export const ChapterWriteStreamBar: React.FC<ChapterWriteStreamBarProps> = React.memo(({
  writeStreamState,
  theme,
  onStop,
  onResume,
  onUndo,
  onAdopt,
  onDiscard,
}) => {
  const { active, finishedLabel, pending, previewText } = writeStreamState;
  if (!active && !finishedLabel && !pending) {
    return null;
  }
  const showPreview = Boolean(previewText?.trim()) && (active || pending);
  const elapsed = writeStreamState.elapsedSeconds ?? 0;
  const streaming = writeStreamState.words > 0;

  return (
    <div
      data-testid="write-stream-waiting"
      style={{
        flexShrink: 0,
        display: 'flex',
        flexDirection: 'column',
        gap: 6,
        padding: '6px 12px',
        fontSize: 12,
        color: theme.textSecondary,
        borderBottom: `1px solid ${pending ? 'var(--ds-warning, #d48806)' : theme.border}`,
        background: 'var(--ds-surface-hover, transparent)',
        userSelect: 'none',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        {active ? (
          <>
            <span style={{ fontWeight: 600, color: theme.textPrimary }}>
              {streaming ? 'AI 续写中：正在生成' : 'AI 续写中：等待模型返回'}
            </span>
            <span>
              {streaming
                ? `已生成 ${writeStreamState.words} 字 · 已等 ${elapsed} 秒 · 隔离预览中，过门禁才写入正文`
                : `已等 ${elapsed} 秒 · 120 秒无返回自动取消并说明原因`}
            </span>
            {!streaming && (
              <span
                aria-hidden
                style={{ flex: '0 1 220px', height: 6, borderRadius: 3, background: 'var(--ds-border, #e5e5e5)', overflow: 'hidden' }}
              >
                <span
                  style={{
                    display: 'block',
                    height: '100%',
                    width: `${Math.min(95, Math.round((elapsed / 120) * 100))}%`,
                    background: 'var(--ds-success-500, #22a06b)',
                    transition: 'width 1s linear',
                  }}
                />
              </span>
            )}
            {writeStreamState.words === 0 && writeStreamState.queueNote && (
              <span style={{ color: 'var(--ds-warning, #d48806)' }}>{writeStreamState.queueNote}</span>
            )}
            <Button size="small" danger onClick={onStop} style={{ marginLeft: 'auto' }}>
              取消续写
            </Button>
          </>
        ) : (
          <>
            <span style={{ color: pending ? 'var(--ds-warning, #d48806)' : theme.textSecondary }}>
              {finishedLabel}
            </span>
            {pending && onAdopt && (
              <Button size="small" type="primary" disabled={!pending.text?.trim()} onClick={onAdopt}>
                仍要采纳，写入正文
              </Button>
            )}
            {pending && onDiscard && (
              <Button size="small" danger onClick={onDiscard}>
                丢弃
              </Button>
            )}
            {writeStreamState.canResume && onResume && (
              <Button size="small" onClick={onResume}>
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
      {showPreview && (
        <div
          aria-label="续写隔离预览（未写入正文）"
          style={{
            maxHeight: 180,
            overflowY: 'auto',
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
            lineHeight: 1.7,
            padding: '8px 10px',
            borderRadius: 6,
            background: 'var(--ds-surface-muted, rgba(127,127,127,0.08))',
            color: theme.textSecondary,
            userSelect: 'text',
          }}
        >
          {previewText}
        </div>
      )}
    </div>
  );
});

ChapterWriteStreamBar.displayName = 'ChapterWriteStreamBar';
