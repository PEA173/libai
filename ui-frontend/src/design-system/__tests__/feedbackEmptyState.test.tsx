// @vitest-environment jsdom
/**
 * P0-4 共享空/加载态：EmptyState（小图标+一句说明+一个主行动，容器收高）
 * 与 LoadingSkeleton（卡片/列表轮廓）。四处替换点（书架/扫榜/孵化/封面左栏）
 * 只传原文案与已有主行动，这里锁组件本身的渲染契约。
 */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { EmptyState, LoadingSkeleton } from '../feedback';

describe('EmptyState', () => {
  it('渲染图标、原文案与主行动，点击触发已有 handler', () => {
    const onClick = vi.fn();
    const { container } = render(
      <EmptyState
        icon="library"
        title="还没有作品，点击上方按钮创建你的第一部作品"
        action={<button type="button" onClick={onClick}>新建作品</button>}
      />,
    );
    expect(screen.getByText('还没有作品，点击上方按钮创建你的第一部作品')).toBeInTheDocument();
    expect(container.querySelector('.ds-empty-icon svg')).toBeTruthy();
    expect(container.querySelector('.ant-empty')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '新建作品' }));
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('无主行动时不编造按钮；compact 给窄栏收内边距', () => {
    const { container } = render(<EmptyState icon="image" title="暂无生成记录" size="compact" />);
    expect(screen.queryByRole('button')).toBeNull();
    expect(container.querySelector('.ds-empty-state-compact')).toBeTruthy();
  });
});

describe('LoadingSkeleton', () => {
  it('cards 变体：封面轮廓+行数与 count 一致，label 可见且作状态名', () => {
    const { container } = render(<LoadingSkeleton variant="cards" count={8} label="正在加载作品…" />);
    expect(screen.getByRole('status', { name: '正在加载作品…' })).toBeInTheDocument();
    expect(screen.getByText('正在加载作品…')).toBeInTheDocument();
    expect(container.querySelectorAll('.ds-skeleton-book-card')).toHaveLength(8);
    expect(container.querySelectorAll('.ds-skeleton-cover')).toHaveLength(8);
  });

  it('list 变体：thumb 带封面缩略轮廓，无 label 时只作无障碍状态名', () => {
    const { container } = render(<LoadingSkeleton variant="list" thumb count={5} />);
    expect(screen.getByRole('status', { name: '加载中' })).toBeInTheDocument();
    expect(container.querySelectorAll('.ds-skeleton-row')).toHaveLength(5);
    expect(container.querySelectorAll('.ds-skeleton-thumb')).toHaveLength(5);
  });
});
