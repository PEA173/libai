// @vitest-environment jsdom
/**
 * 2026-12-21 用户截图两毛病：
 * 1. 章节字数必须精确到个位（2314字），不用 2.3k / 1.2万 约数；
 * 2. 章节目录双滚动条：外层容器不许再 overflow-y-auto，只剩虚拟列表一条。
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';

import SidebarDirectory from '../SidebarDirectory';
import { formatWordCount } from '@/views/bookshelf/bookshelfHelpers';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;
if (!window.matchMedia) {
  (window as any).matchMedia = () => ({
    matches: false, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  });
}
Element.prototype.scrollIntoView = vi.fn();

vi.mock('@/api/novel', () => ({
  novelApi: {
    listRecycleChapters: vi.fn(async () => []),
    restoreRecycleChapter: vi.fn(async () => {}),
    deleteRecycleChapter: vi.fn(async () => {}),
    emptyRecycleChapters: vi.fn(async () => 0),
  },
}));

const THEME = {
  border: '#eee', activeBg: '#eef', accent: '#06c', textSecondary: '#666',
  textTertiary: '#999', hoverBg: '#f5f5f5', textPrimary: '#111',
};

describe('章节目录字数精确 + 单滚动条', () => {
  it('字数显示到个位，不出现 k/万 约数', async () => {
    render(
      <App>
        <SidebarDirectory
          treeData={[
            { key: 'c1', title: '第1章 你说谎了！', rawTitle: '你说谎了！', wordCount: 2314 },
            { key: 'c2', title: '第2章 说谎者会被枪杀', rawTitle: '说谎者会被枪杀', wordCount: 12345 },
            { key: 'c3', title: '第3章 空章', rawTitle: '空章', wordCount: 0 },
          ]}
          chapterList={[]}
          selectedChapter="c1"
          onSelectChapter={() => {}}
          onAddChapter={() => {}}
          onDeleteChapter={() => {}}
          onRenameChapter={() => {}}
          theme={THEME}
        />
      </App>,
    );
    expect(await screen.findByText('2,314字')).toBeInTheDocument();
    expect(screen.getByText('12,345字')).toBeInTheDocument();
    expect(screen.getByText('0字')).toBeInTheDocument();
    expect(screen.queryByText(/2\.3k|1\.2万/)).toBeNull();
  });

  it('列表外层容器 overflow-hidden，不与虚拟列表双滚动', () => {
    const { container } = render(
      <App>
        <SidebarDirectory
          treeData={[{ key: 'c1', title: '第一章', rawTitle: '第一章', wordCount: 100 }]}
          chapterList={[]}
          selectedChapter="c1"
          onSelectChapter={() => {}}
          onAddChapter={() => {}}
          onDeleteChapter={() => {}}
          onRenameChapter={() => {}}
          theme={THEME}
        />
      </App>,
    );
    const tree = container.querySelector('.vram-dir-tree') as HTMLElement;
    const listWrap = tree.parentElement as HTMLElement;
    expect(listWrap.className).toContain('overflow-hidden');
    expect(listWrap.className).not.toContain('overflow-y-auto');
    // 底部新建章节按钮在固定区，不随列表滚走也不被裁
    expect(screen.getByTestId('sidebar-add-chapter')).toBeInTheDocument();
  });

  it('书卡/书架总字数同样精确到个位', () => {
    expect(formatWordCount(283261)).toBe('283,261字');
    expect(formatWordCount(2314)).toBe('2,314字');
    expect(formatWordCount(0)).toBe('0字');
  });
});
