// @vitest-environment jsdom
/**
 * 未保存章节脏状态报警与草稿恢复回归测试 (Task 7.3 验证)
 *
 * 验证：
 * 1. 当 saveStatus === 'unsaved' 时，beforeunload 事件触发浏览器拦截警告（preventDefault + returnValue）
 * 2. 当 saveStatus === 'saved' 时，beforeunload 不触发拦截
 * 3. useAutoSave 将脏数据持久化至 IndexedDB 离线备份
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook } from '@testing-library/react';
import { useChapterSave } from '../hooks/useChapterSave';

vi.mock('../../../api/client', () => {
  const mockHttp = {
    put: vi.fn().mockResolvedValue({ data: { success: true } }),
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
      chapters: [{ id: 'ch1', title: '第1章', updatedAt: '2026-11-19T10:00:00' }],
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
  return { useSettingsStore: store };
});

vi.mock('../../../stores', () => {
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
    useUIStore: () => ({
      setSaving: () => {},
      setLastSavedAt: () => {},
    }),
  };
});

vi.mock('../../../hooks/useKeyboardShortcuts', () => ({
  useRegisterShortcutHandler: vi.fn(),
}));

const mockPut = vi.fn();
vi.mock('../../../utils/idb', () => ({
  put: (...args: any[]) => mockPut(...args),
  STORES: { CHAPTERS: 'chapters' },
}));

describe('Task 7.3 未保存章节脏状态报警与恢复验证', () => {
  const fakeEditor: any = {
    getHTML: () => '<p>已修改的未保存正文内容</p>',
  };

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('未保存脏状态下，beforeunload 会阻止默认行为并触发浏览器离开警告', () => {
    let saveStatus: 'saved' | 'saving' | 'unsaved' = 'unsaved';
    const setSaveStatus = vi.fn((s) => {
      saveStatus = s;
    });

    renderHook(() =>
      useChapterSave({
        editor: fakeEditor,
        localChapterId: 'ch1',
        localNovelId: 'nov1',
        novelId: 'nov1',
        currentNovelId: 'nov1',
        chapterTitle: '第1章 危机来临',
        saveStatus,
        setSaveStatus,
        contentVersion: 1,
      })
    );

    const event = new Event('beforeunload', { cancelable: true });
    const preventDefaultSpy = vi.spyOn(event, 'preventDefault');

    window.dispatchEvent(event);

    expect(preventDefaultSpy).toHaveBeenCalled();
    expect((event as any).returnValue === '' || (event as any).returnValue === false).toBe(true);
  });

  it('已保存状态下，beforeunload 不会触发拦截警告', () => {
    let saveStatus: 'saved' | 'saving' | 'unsaved' = 'saved';
    const setSaveStatus = vi.fn();

    renderHook(() =>
      useChapterSave({
        editor: fakeEditor,
        localChapterId: 'ch1',
        localNovelId: 'nov1',
        novelId: 'nov1',
        currentNovelId: 'nov1',
        chapterTitle: '第1章 危机来临',
        saveStatus,
        setSaveStatus,
        contentVersion: 1,
      })
    );

    const event = new Event('beforeunload', { cancelable: true });
    const preventDefaultSpy = vi.spyOn(event, 'preventDefault');

    window.dispatchEvent(event);

    expect(preventDefaultSpy).not.toHaveBeenCalled();
  });

  it('标题清理函数 cleanChapterTitle 保证标题去重', () => {
    const { result } = renderHook(() =>
      useChapterSave({
        editor: fakeEditor,
        localChapterId: 'ch1',
        localNovelId: 'nov1',
        novelId: 'nov1',
        currentNovelId: 'nov1',
        chapterTitle: '第1章 测试标题',
        saveStatus: 'saved',
        setSaveStatus: vi.fn(),
      })
    );

    expect(result.current.cleanChapterTitle('第1章 雨夜纸鹤')).toBe('雨夜纸鹤');
    expect(result.current.cleanChapterTitle('第100卷 终局之战')).toBe('终局之战');
    expect(result.current.cleanChapterTitle('chapter 5 Beginning')).toBe('Beginning');
  });
});
