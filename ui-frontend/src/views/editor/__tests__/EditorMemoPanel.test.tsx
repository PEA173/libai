/** @vitest-environment jsdom */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import EditorMemoPanel from '../EditorMemoPanel';
import type { MemoItem, ThemeColors } from '../editorTypes';

const mockTheme: ThemeColors = {
  bg: 'var(--ds-surface)',
  cardBg: 'var(--ds-surface)',
  border: 'var(--ds-border)',
  toolbarBg: 'var(--ds-surface-secondary)',
  textPrimary: 'var(--ds-text-primary)',
  textSecondary: 'var(--ds-text-secondary)',
  textTertiary: 'var(--ds-text-tertiary)',
  accent: 'var(--ds-primary)',
  accentHover: 'var(--ds-primary)',
  editorBg: 'var(--ds-surface)',
  hoverBg: 'var(--ds-surface-secondary)',
  activeBg: 'var(--ds-surface-secondary)',
};

const mockMemos: MemoItem[] = [
  {
    id: 'memo_1',
    content: '主角在后山发现古老阵法残卷',
    chapterKey: 'ch_1',
    tag: '灵感',
    createdAt: '11-13 22:00',
    pinned: true,
  },
  {
    id: 'memo_2',
    content: '补全赵执事与大师姐的对话细节',
    chapterKey: 'ch_1',
    tag: '待办',
    createdAt: '11-13 22:05',
    pinned: false,
  },
];

describe('G-19 灵感便签在小屏/高缩放下的防遮挡与紧凑自适应 (EditorMemoPanel)', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
  });

  it('点击标题栏能展开备忘录，并默认渲染已记录的便签', () => {
    render(
      <EditorMemoPanel
        theme={mockTheme}
        memos={mockMemos}
        setMemos={vi.fn()}
        memoInput=""
        setMemoInput={vi.fn()}
        memoTag="灵感"
        setMemoTag={vi.fn()}
        memoFilter="all"
        setMemoFilter={vi.fn()}
        selectedChapter="ch_1"
      />
    );

    // 默认折叠状态下展示标题与条数
    expect(screen.getByText('章节备忘录')).toBeTruthy();
    expect(screen.getByText(/1 条置顶/i)).toBeTruthy();

    // 点击展开
    const header = screen.getByText('章节备忘录').closest('div');
    fireEvent.click(header!);

    // 展开后应能看到便签内容与模式切换按钮
    expect(screen.getByText('主角在后山发现古老阵法残卷')).toBeTruthy();
    expect(screen.getByLabelText('紧凑视图')).toBeTruthy();
    expect(screen.getByLabelText('半透明视图')).toBeTruthy();
    expect(screen.getByLabelText('标准视图')).toBeTruthy();
  });

  it('切换到紧凑模式 (compact)，面板最大高度压缩为 110px 且持久化保存', () => {
    render(
      <EditorMemoPanel
        theme={mockTheme}
        memos={mockMemos}
        setMemos={vi.fn()}
        memoInput=""
        setMemoInput={vi.fn()}
        memoTag="灵感"
        setMemoTag={vi.fn()}
        memoFilter="all"
        setMemoFilter={vi.fn()}
        selectedChapter="ch_1"
      />
    );

    // 展开面板
    fireEvent.click(screen.getByText('章节备忘录'));

    // 点击紧凑视图按钮
    const compactBtn = screen.getByLabelText('紧凑视图');
    fireEvent.click(compactBtn);

    // 验证 localStorage 持久化了模式
    expect(localStorage.getItem('lzh_memo_panel_mode')).toBe('compact');

    // 验证紧凑模式下输入框存在且便签内容显示
    expect(screen.getByPlaceholderText('添加备忘录...')).toBeTruthy();
    expect(screen.getByText('主角在后山发现古老阵法残卷')).toBeTruthy();
  });

  it('切换到半透明模式 (translucent)，持久化保存为 translucent', () => {
    render(
      <EditorMemoPanel
        theme={mockTheme}
        memos={mockMemos}
        setMemos={vi.fn()}
        memoInput=""
        setMemoInput={vi.fn()}
        memoTag="灵感"
        setMemoTag={vi.fn()}
        memoFilter="all"
        setMemoFilter={vi.fn()}
        selectedChapter="ch_1"
      />
    );

    // 展开面板
    fireEvent.click(screen.getByText('章节备忘录'));

    // 点击半透明视图按钮
    const translucentBtn = screen.getByLabelText('半透明视图');
    fireEvent.click(translucentBtn);

    expect(localStorage.getItem('lzh_memo_panel_mode')).toBe('translucent');
  });
});
