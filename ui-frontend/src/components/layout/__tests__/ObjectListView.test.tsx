// @vitest-environment jsdom
/**
 * 作品列表与孵化列表共用一个泛型组件。
 * 分开写两份的结局一定是两份行为漂移（一份搜索大小写敏感、一份不敏感），
 * 所以这里对泛型本身下断言，而不是对两个业务实例各写一遍。
 */
import { describe, it, expect, vi } from 'vitest';
import type { ComponentProps } from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import ObjectListView, { type ListRow } from '../sidebarViews/ObjectListView';

const rows: ListRow[] = [
  { id: 'n1', title: '退潮第七天', meta: '3 章 · 1.2 万字' },
  { id: 'n2', title: '旧城灯火', meta: '17 章 · 8.4 万字' },
  { id: 'n3', title: 'TEST 草稿', meta: '草稿' },
];

function renderList(props: Partial<ComponentProps<typeof ObjectListView>> = {}) {
  return render(
    <App>
      <ObjectListView
        rows={rows}
        activeId="n1"
        onSelect={vi.fn()}
        searchPlaceholder="搜索作品"
        emptyText="还没有作品"
        {...props}
      />
    </App>,
  );
}

describe('ObjectListView', () => {
  it('渲染全部行，选中行带 aria-current', () => {
    renderList();
    expect(screen.getAllByRole('button', { name: /退潮第七天|旧城灯火|TEST 草稿/ })).toHaveLength(3);
    expect(screen.getByRole('button', { name: /退潮第七天/ })).toHaveAttribute('aria-current', 'true');
    expect(screen.getByRole('button', { name: /旧城灯火/ })).not.toHaveAttribute('aria-current');
  });

  it('搜索按标题过滤且大小写不敏感', () => {
    renderList();
    fireEvent.change(screen.getByPlaceholderText('搜索作品'), { target: { value: 'test' } });
    expect(screen.getAllByRole('button')).toHaveLength(1);
    expect(screen.getByText('TEST 草稿')).toBeInTheDocument();
  });

  it('搜索无结果时给出「没有匹配项」而不是「还没有作品」', () => {
    renderList();
    fireEvent.change(screen.getByPlaceholderText('搜索作品'), { target: { value: '不存在的书名' } });
    expect(screen.getByText('没有匹配项')).toBeInTheDocument();
    expect(screen.queryByText('还没有作品')).not.toBeInTheDocument();
  });

  it('空列表显示 emptyText', () => {
    renderList({ rows: [] });
    expect(screen.getByText('还没有作品')).toBeInTheDocument();
  });

  it('传入 action 才渲染新建按钮，点击回调不带参数', () => {
    const onAction = vi.fn();
    renderList({ action: { label: '新建作品', onClick: onAction } });
    fireEvent.click(screen.getByText('新建作品'));
    // props 声明的是 () => void；直接 onClick={action.onClick} 会把 MouseEvent 塞进去，
    // 调用方便宜拿到一个类型上不存在的第一参
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(onAction).toHaveBeenCalledWith();
  });

  it('badge 渲染成标题前缀（Task 6 用「已转正式作品」标记已转化的孵化项目）', () => {
    renderList({
      rows: [{ id: 'p1', title: '孵化·废弃站台', badge: '已转正式作品' }],
      activeId: null,
    });
    expect(screen.getByRole('button', { name: /^\[已转正式作品\] 孵化·废弃站台$/ })).toBeInTheDocument();
  });

  it('loading 时显示加载态而不是空态', () => {
    renderList({ rows: [], loading: true });
    expect(screen.getByRole('status')).toBeInTheDocument();
    expect(screen.queryByText('还没有作品')).not.toBeInTheDocument();
  });

  it('当筛选后 rows 为空但有分类筛选或 totalCount > 0 时，保留搜索框与分类按钮，仅展示无匹配项', () => {
    const onFilterChange = vi.fn();
    renderList({
      rows: [],
      totalCount: 5,
      filters: [
        { label: '全部', value: 'all' },
        { label: '女频', value: 'female' },
      ],
      activeFilter: 'female',
      onFilterChange,
    });
    expect(screen.getByPlaceholderText('搜索作品')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: '全部' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: '女频' })).toBeInTheDocument();
    expect(screen.getByText('没有匹配项')).toBeInTheDocument();
    expect(screen.queryByText('还没有作品')).not.toBeInTheDocument();
  });
});
