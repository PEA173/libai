// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { ChapterWriteStreamBar } from './ChapterWriteStreamBar';

const theme = {
  border: '#ddd',
  textPrimary: '#111',
  textSecondary: '#666',
  accent: '#36c',
} as any;

describe('ChapterWriteStreamBar 等待条', () => {
  it('等待模型时整行固定展示阶段秒数，不浮在正文上', () => {
    const onStop = vi.fn();
    render(
      <ChapterWriteStreamBar
        theme={theme}
        onStop={onStop}
        writeStreamState={{ active: true, words: 0, finishedLabel: null, elapsedSeconds: 4 }}
      />,
    );
    const bar = screen.getByTestId('write-stream-waiting');
    expect(bar.style.position).not.toBe('absolute');
    expect(screen.getByText('AI 续写中：等待模型返回')).toBeTruthy();
    expect(screen.getByText(/已等 4 秒/)).toBeTruthy();
    fireEvent.click(screen.getByText('取消续写'));
    expect(onStop).toHaveBeenCalledTimes(1);
  });

  it('生成中显示字数和隔离预览说明', () => {
    render(
      <ChapterWriteStreamBar
        theme={theme}
        onStop={() => {}}
        writeStreamState={{ active: true, words: 128, finishedLabel: null, elapsedSeconds: 9, previewText: '预览正文' }}
      />,
    );
    expect(screen.getByText('AI 续写中：正在生成')).toBeTruthy();
    expect(screen.getByText(/已生成 128 字/)).toBeTruthy();
    expect(screen.getByText('预览正文')).toBeTruthy();
  });
});
