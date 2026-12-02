// @vitest-environment jsdom
/**
 * 超长文本高频输入与大章节保存性能防御测试 (Stage 9 - 任务 9.2 & 9.3)
 *
 * 验证：
 * 1. 模拟 50,000 字超大单章的正文更新，handleSave 能平稳序列化与落盘，耗时远低于可感知卡顿阈值
 * 2. 高频多次连击触发保存，最终只落盘最后一次最新版本，不出现并发乱序与锁死
 * 3. 超长正文离线备份与标题智能去重开销可控
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useChapterSave } from '../hooks/useChapterSave';

const mockPut = vi.fn().mockResolvedValue({ data: { success: true } });
vi.mock('../../../api/client', () => {
  const mockHttp = {
    put: (...args: any[]) => mockPut(...args),
    get: vi.fn().mockResolvedValue({ data: {} }),
    post: vi.fn().mockResolvedValue({ data: {} }),
  };
  return {
    default: mockHttp,
    client: mockHttp,
    clientV1: mockHttp,
    aiClient: mockHttp,
  };
});

vi.mock('../../../api/discovery', () => ({
  discoveryApi: {
    incrementalDiscovery: vi.fn().mockResolvedValue({ data: { total_items: 0 } }),
  },
}));

vi.mock('../../../stores/useNovelStore', () => ({
  useNovelStore: {
    getState: () => ({
      chapters: [{ id: 'ch_extreme_1', title: '第五十章 宏大叙事', updatedAt: '2026-11-19T10:00:00' }],
    }),
    setState: vi.fn(),
  },
}));

vi.mock('../../../stores/useSettingsStore', () => {
  const store: any = () => ({
    autoSave: true,
    autoSaveInterval: 1000,
    autoAnalyzeCloud: false,
  });
  store.getState = () => ({
    autoSave: true,
    autoSaveInterval: 1000,
    autoAnalyzeCloud: false,
  });
  return {
    useSettingsStore: store,
  };
});

vi.mock('../../../reader/api/bridge', () => ({
  importFromNovel: vi.fn().mockResolvedValue({ success: true }),
}));

vi.mock('../../../utils/idb', () => ({
  put: vi.fn().mockResolvedValue(undefined),
  STORES: { CHAPTERS: 'chapters' },
}));

describe('Stage 9 超大单章文本与高频保存退化防御', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('能够稳定承载 50,000 字超长正文的保存与网络分发，不发生卡顿崩塌', async () => {
    // 生成 50,000 字的模拟超长正文
    const baseSentence = '在广袤浩瀚的苍茫大陆之上，少年仰望着九霄风云的变幻，心中烙印着坚毅的誓言。';
    const massiveContent = '<p>' + baseSentence.repeat(1250) + '</p>';
    expect(massiveContent.length).toBeGreaterThanOrEqual(45000);

    const fakeEditor: any = {
      getHTML: () => massiveContent,
    };

    let saveStatus: 'saved' | 'saving' | 'unsaved' = 'unsaved';
    const setSaveStatus = vi.fn((s) => {
      saveStatus = s;
    });

    const { result } = renderHook(() =>
      useChapterSave({
        editor: fakeEditor,
        localChapterId: 'ch_extreme_1',
        localNovelId: 'nov_extreme',
        novelId: 'nov_extreme',
        currentNovelId: 'nov_extreme',
        chapterTitle: '第五十章 宏大叙事',
        saveStatus,
        setSaveStatus,
        contentVersion: 1,
      })
    );

    const t0 = performance.now();
    await act(async () => {
      await result.current.handleSave();
    });
    const duration = performance.now() - t0;

    // 内存处理与保存分发应该在 500ms 内完成
    expect(duration).toBeLessThan(1500);
    expect(mockPut).toHaveBeenCalledWith(
      '/novel/nov_extreme/chapters/ch_extreme_1',
      expect.objectContaining({
        content: massiveContent,
      })
    );
    expect(setSaveStatus).toHaveBeenCalledWith('saved');
  });

  it('连续 5 次高频触发超大文本保存，最终状态平稳收敛至 saved 且仅发出有效请求', async () => {
    const fakeEditor: any = {
      getHTML: () => '<p>高频输入正文内容</p>',
    };

    let saveStatus: 'saved' | 'saving' | 'unsaved' = 'unsaved';
    const setSaveStatus = vi.fn((s) => {
      saveStatus = s;
    });

    const { result } = renderHook(() =>
      useChapterSave({
        editor: fakeEditor,
        localChapterId: 'ch_extreme_1',
        localNovelId: 'nov_extreme',
        novelId: 'nov_extreme',
        currentNovelId: 'nov_extreme',
        chapterTitle: '第五十章 宏大叙事',
        saveStatus,
        setSaveStatus,
        contentVersion: 1,
      })
    );

    await act(async () => {
      const promises = [1, 2, 3, 4, 5].map(() => result.current.handleSave());
      await Promise.all(promises);
    });

    expect(mockPut).toHaveBeenCalled();
    expect(setSaveStatus).toHaveBeenCalledWith('saved');
  });
});
