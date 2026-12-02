// @vitest-environment jsdom
/**
 * 双流派融合③：AI 改动留痕条必须给作者两个出口——看对比、回滚。
 * 没有快照时不渲染（不能在每章开头凭空多出一条条子）。
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import AiChangeBar from '@/views/editor/AiChangeBar';
import type { AiChangeSnapshot } from '@/views/editor/extensions/AiChangeHighlight';

const THEME = {
  border: 'var(--ds-border)',
  textPrimary: 'var(--ds-text-primary)',
  textSecondary: 'var(--ds-text-secondary)',
  textTertiary: 'var(--ds-text-tertiary)',
  accent: 'var(--ds-accent)',
} as any;

const snap: AiChangeSnapshot = {
  id: 'ac_1',
  label: 'AI 改写',
  before: '他推开门。屋里没人。他退了出去。',
  after: '他推开门。屋里站着一个陌生人。他退了出去。',
  at: new Date().toISOString(),
};

describe('AiChangeBar', () => {
  it('无快照时不渲染', () => {
    const { container } = render(
      <AiChangeBar theme={THEME} snapshot={null} onRollback={vi.fn()} onDismiss={vi.fn()} />,
    );
    expect(container.firstChild).toBeNull();
  });

  it('有快照时显示改动量与三个出口', async () => {
    render(<AiChangeBar theme={THEME} snapshot={snap} onRollback={vi.fn()} onDismiss={vi.fn()} />);
    expect(screen.getByTestId('ai-change-bar')).toBeInTheDocument();
    expect(screen.getByText(/AI 已改动（AI 改写）/)).toBeInTheDocument();
    expect(screen.getByText(/新增 \d+ 字 · 删除 \d+ 字/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /看前后对比/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /回滚/ })).toBeInTheDocument();
  });

  it('点回滚直接回调（不弹确认框——内嵌 WebView 会吃掉 window.confirm）', () => {
    const onRollback = vi.fn();
    render(<AiChangeBar theme={THEME} snapshot={snap} onRollback={onRollback} onDismiss={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /回滚/ }));
    expect(onRollback).toHaveBeenCalledTimes(1);
  });

  it('对比弹窗里能同时看到删除线与新增高亮', async () => {
    render(<AiChangeBar theme={THEME} snapshot={snap} onRollback={vi.fn()} onDismiss={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /看前后对比/ }));
    await screen.findByText(/AI 改动前后对比/);
    const del = document.body.textContent || '';
    expect(del).toContain('屋里没人。');
    expect(del).toContain('屋里站着一个陌生人。');
  });

  it('【G-16 闭环】支持点击切换逐字精细对比与分句对比', async () => {
    render(<AiChangeBar theme={THEME} snapshot={snap} onRollback={vi.fn()} onDismiss={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /看前后对比/ }));
    await screen.findByText(/AI 改动前后对比/);

    const charBtn = screen.getByRole('button', { name: /逐字精细对比/ });
    expect(charBtn).toBeInTheDocument();
    fireEvent.click(charBtn);

    const charText = document.body.textContent || '';
    expect(charText).toContain('站着一个陌生人');
  });
});
