// @vitest-environment jsdom
/**
 * 功能漏批4 B-01：章节目录「已删除章节」回收站入口。
 * 列表/恢复/彻底删除/清空接 novelApi；彻底删除二次确认；失败明示。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';

import SidebarDirectory from '../SidebarDirectory';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;
if (!window.matchMedia) {
  (window as any).matchMedia = () => ({
    matches: false, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  });
}

const ITEMS = [
  {
    id: 'r1', chapterId: 'c9', title: '第九章 决战', chapterNumber: 9,
    wordCount: 3200, deletedAt: '2026-12-19T10:00:00',
  },
  {
    id: 'r2', chapterId: 'c10', title: '第十章 余波', chapterNumber: 10,
    wordCount: 800, deletedAt: '2026-12-19T11:00:00',
  },
];

const h = vi.hoisted(() => ({
  list: vi.fn(async () => [...ITEMS]),
  restore: vi.fn(async () => {}),
  del: vi.fn(async () => {}),
  empty: vi.fn(async () => 2),
}));

vi.mock('@/api/novel', () => ({
  novelApi: {
    listRecycleChapters: h.list,
    restoreRecycleChapter: h.restore,
    deleteRecycleChapter: h.del,
    emptyRecycleChapters: h.empty,
  },
}));

const THEME = {
  border: '#eee', activeBg: '#eef', accent: '#06c', textSecondary: '#666',
  textTertiary: '#999', hoverBg: '#f5f5f5', textPrimary: '#111',
};

function wrap(onRestored = vi.fn()) {
  return {
    onRestored,
    ...render(
      <App>
        <SidebarDirectory
          treeData={[{ key: 'c1', title: '第一章', rawTitle: '第一章', wordCount: 100 }]}
          chapterList={[]}
          selectedChapter="c1"
          onSelectChapter={() => {}}
          onAddChapter={() => {}}
          onAddChapterAfter={() => {}}
          onDeleteChapter={() => {}}
          onRenameChapter={() => {}}
          novelId="n1"
          onChaptersRestored={onRestored}
          theme={THEME}
        />
      </App>,
    ),
  };
}

beforeEach(() => {
  h.list.mockClear(); h.restore.mockClear(); h.del.mockClear(); h.empty.mockClear();
  h.list.mockResolvedValue([...ITEMS]);
  h.restore.mockResolvedValue(undefined);
});

describe('SidebarDirectory 已删除章节回收站', () => {
  it('展开后列出已删除章节，恢复调用端点并回调父级重载', async () => {
    const { onRestored } = wrap();
    fireEvent.click(await screen.findByTestId('chapter-recycle-toggle'));
    expect(await screen.findByText('第九章 决战')).toBeInTheDocument();
    expect(screen.getByText(/3200 字/)).toBeInTheDocument();
    const row = document.querySelector('[data-recycle-item="r1"]') as HTMLElement;
    fireEvent.click(within(row).getByRole('button', { name: /恢复/ }));
    await waitFor(() => expect(h.restore).toHaveBeenCalledWith('n1', 'r1'));
    await waitFor(() => expect(onRestored).toHaveBeenCalled());
  });

  it('彻底删除要二次确认，确认后才调用端点', async () => {
    wrap();
    fireEvent.click(await screen.findByTestId('chapter-recycle-toggle'));
    await screen.findByText('第十章 余波');
    const row = document.querySelector('[data-recycle-item="r2"]') as HTMLElement;
    fireEvent.click(within(row).getByRole('button', { name: '彻底删除' }));
    expect(h.del).not.toHaveBeenCalled();
    // Popconfirm 的确认按钮在弹层里，与行内按钮同名，取弹层内那个
    const pop = await waitFor(() => {
      const el = document.querySelector('.ant-popconfirm') as HTMLElement | null;
      expect(el).not.toBeNull();
      return el as HTMLElement;
    });
    fireEvent.click(within(pop).getByRole('button', { name: '彻底删除' }));
    await waitFor(() => expect(h.del).toHaveBeenCalledWith('n1', 'r2'));
  });

  it('列表读取失败明示，不说成回收站是空的', async () => {
    h.list.mockRejectedValue(new Error('回收站列表读取失败'));
    wrap();
    fireEvent.click(await screen.findByTestId('chapter-recycle-toggle'));
    const err = await screen.findByTestId('chapter-recycle-error');
    expect(err.textContent).toContain('回收站列表读取失败');
    expect(screen.queryByText('没有已删除的章节')).not.toBeInTheDocument();
  });
});
