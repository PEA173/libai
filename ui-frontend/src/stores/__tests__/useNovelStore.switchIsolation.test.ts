// @vitest-environment jsdom
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { useNovelStore } from '../useNovelStore';
import type { Novel, Chapter } from '../../types/models';

describe('useNovelStore 多作品切换数据隔离与残留清理', () => {
  const novelA: Novel = {
    id: 'novel_a_101',
    title: '作品A：剑道第一仙',
    author: '测试作者',
    description: '仙侠大作',
    genre: ['xianxia'],
    tags: ['修仙'],
    status: 'ongoing',
    wordCount: 50000,
    chapterCount: 20,
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
  };

  const novelB: Novel = {
    id: 'novel_b_202',
    title: '作品B：科技大时代',
    author: '测试作者',
    description: '都市科幻',
    genre: ['scifi'],
    tags: ['科幻'],
    status: 'ongoing',
    wordCount: 30000,
    chapterCount: 10,
    createdAt: '2026-01-02T00:00:00Z',
    updatedAt: '2026-01-02T00:00:00Z',
  };

  const chapterA1: Chapter = {
    id: 'ch_a_1',
    novelId: 'novel_a_101',
    volumeId: 'vol_1',
    title: '第一章 天赋异禀',
    content: '第一章正文',
    order: 1,
    wordCount: 2000,
    status: 'published',
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
  };

  beforeEach(() => {
    // 重置状态
    useNovelStore.setState({
      novels: [novelA, novelB],
      currentNovel: null,
      chapters: [],
      currentChapter: null,
      guardResults: null,
      arcResult: null,
      outlineVersions: [],
      currentOutline: null,
      revisionResult: null,
    });
  });

  it('切换到不同作品时应彻底清空前一作品的章节、大纲与分析缓存', () => {
    const store = useNovelStore.getState();

    // 先选中作品 A 并写入章节和假数据
    store.setCurrentNovel(novelA);
    useNovelStore.setState({
      chapters: [chapterA1],
      currentChapter: chapterA1,
      guardResults: { passed: true, issues: [] } as any,
      outlineVersions: [{ id: 'ov1', name: '大纲A' }] as any,
    });

    expect(useNovelStore.getState().currentNovel?.id).toBe('novel_a_101');
    expect(useNovelStore.getState().chapters.length).toBe(1);
    expect(useNovelStore.getState().currentChapter?.id).toBe('ch_a_1');
    expect(useNovelStore.getState().guardResults).not.toBeNull();
    expect(useNovelStore.getState().outlineVersions.length).toBe(1);

    // 监听全局派发的切换事件
    const dispatchSpy = vi.spyOn(window, 'dispatchEvent');

    // 切换到作品 B
    useNovelStore.getState().setCurrentNovel(novelB);

    const afterSwitch = useNovelStore.getState();
    expect(afterSwitch.currentNovel?.id).toBe('novel_b_202');
    // 关键断言：前一作品的所有关联数据全部被清空，杜绝串书与脏数据残留
    expect(afterSwitch.chapters).toEqual([]);
    expect(afterSwitch.currentChapter).toBeNull();
    expect(afterSwitch.guardResults).toBeNull();
    expect(afterSwitch.outlineVersions).toEqual([]);

    expect(dispatchSpy).toHaveBeenCalled();
  });

  it('传入相同作品时应保留当前已有章节状态不被误刷新', () => {
    const store = useNovelStore.getState();
    store.setCurrentNovel(novelA);
    useNovelStore.setState({
      chapters: [chapterA1],
      currentChapter: chapterA1,
    });

    // 再次设置相同作品（如更新了 title 或简介元数据）
    const updatedNovelA = { ...novelA, description: '更新后的简介' };
    useNovelStore.getState().setCurrentNovel(updatedNovelA);

    const state = useNovelStore.getState();
    expect(state.currentNovel?.description).toBe('更新后的简介');
    expect(state.chapters.length).toBe(1);
    expect(state.currentChapter?.id).toBe('ch_a_1');
  });
});
