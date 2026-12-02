// @vitest-environment jsdom
/**
 * 侧栏入口列表是「模型与设置」组里除活动栏之外唯一的入口。
 * T-206 把历史对话登记进来之后，这里钉两件事：这一行真的渲染出来，
 * 且点它是真导航到 /history（注册表有 path 却渲染成死按钮 = 假绿）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import EntriesView from '../EntriesView';
import { findActivityItem } from '@/workspace/activityRegistry';

const navigate = vi.fn();
vi.mock('react-router-dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router-dom')>();
  return { ...actual, useNavigate: () => navigate };
});

function renderSystemEntries() {
  const itemIds = findActivityItem('system')?.itemIds ?? [];
  return render(
    <MemoryRouter initialEntries={['/settings']}>
      <EntriesView itemIds={itemIds} />
    </MemoryRouter>,
  );
}

describe('EntriesView — 模型与设置组', () => {
  beforeEach(() => navigate.mockClear());

  it('列出「历史对话」且点击导航到 /history', () => {
    renderSystemEntries();
    const row = screen.getByRole('button', { name: /历史对话/ });
    expect(row).toBeEnabled();
    fireEvent.click(row);
    expect(navigate).toHaveBeenCalledWith('/history');
  });

  it('注册表引用的 id 全部存在，不出现「导航注册表缺失」', () => {
    renderSystemEntries();
    expect(screen.queryByText(/导航注册表缺失/)).not.toBeInTheDocument();
  });
});
