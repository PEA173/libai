// @vitest-environment jsdom
/**
 * P0-1 useChapterSave 行为级：
 * - 保存飞行中切章：回包不把新章标 saved、不串写 store
 * - 保存失败进 error 态（与 unsaved 分开）
 * - pagehide/卸载 beacon/keepalive 兜底带最新快照
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';

const mocks = vi.hoisted(() => ({
  put: vi.fn(),
  modalConfirm: vi.fn(),
  incrementalDiscovery: vi.fn(),
  setCached: vi.fn(),
  storeState: { chapters: [] as any[] },
  setState: vi.fn(),
}));

vi.mock('../../../../api/client', () => ({ default: { put: mocks.put } }));
vi.mock('../../../../api/discovery', () => ({
  discoveryApi: { incrementalDiscovery: mocks.incrementalDiscovery },
}));
vi.mock('../../../../stores/useNovelStore', () => ({
  useNovelStore: Object.assign(() => ({}), {
    getState: () => mocks.storeState,
    setState: mocks.setState,
  }),
  setCachedChapterContent: mocks.setCached,
}));
vi.mock('../../../../stores/useSettingsStore', () => ({
  useSettingsStore: Object.assign(() => ({}), { getState: () => ({ autoAnalyzeCloud: false }) }),
}));
vi.mock('../../../../hooks/useAutoSave', () => ({
  useAutoSave: () => ({ save: vi.fn(), flush: vi.fn() }),
}));
vi.mock('../../../../hooks/useKeyboardShortcuts', () => ({
  useRegisterShortcutHandler: () => {},
}));
vi.mock('antd', () => ({ message: { warning: vi.fn(), error: vi.fn(), success: vi.fn() }, Modal: { confirm: mocks.modalConfirm } }));

import { useChapterSave } from '../useChapterSave';

function makeEditor(html = '<p>正文</p>') {
  return { getHTML: () => html, getText: () => '正文' } as any;
}

function baseProps(over: any = {}) {
  return {
    editor: makeEditor(),
    localChapterId: 'c1',
    localNovelId: 'n1',
    novelId: 'n1',
    currentNovelId: 'n1',
    chapterTitle: '第一章',
    saveStatus: 'unsaved' as const,
    setSaveStatus: vi.fn(),
    contentVersion: 1,
    ...over,
  };
}

describe('useChapterSave P0-1', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.incrementalDiscovery.mockResolvedValue({ data: {} });
    mocks.storeState.chapters = [
      { id: 'c1', novelId: 'n1', title: '第一章', content: '旧', wordCount: 1 },
      { id: 'c2', novelId: 'n1', title: '第二章', content: '二', wordCount: 1 },
    ];
  });
  afterEach(() => { vi.restoreAllMocks(); });

  it('飞行中切章：旧回包不标 saved、不串写新章', async () => {
    let resolvePut: (v: any) => void = () => {};
    mocks.put.mockImplementation(() => new Promise((r) => { resolvePut = r; }));
    const setSaveStatus = vi.fn();
    const { result, rerender } = renderHook(
      (props: any) => useChapterSave(props),
      { initialProps: baseProps({ setSaveStatus }) },
    );
    let savePromise: Promise<void>;
    act(() => { savePromise = result.current.handleSave(); });
    // 飞行中切到 c2 并打了新字
    rerender(baseProps({ setSaveStatus, localChapterId: 'c2', chapterTitle: '第二章', saveStatus: 'unsaved', contentVersion: 2 }));
    await act(async () => { resolvePut({}); await savePromise!; });
    expect(setSaveStatus).not.toHaveBeenCalledWith('saved');
    // store 只更新 c1
    const updated = mocks.setState.mock.calls.at(-1)?.[0]?.chapters;
    if (updated) {
      expect(updated.find((c: any) => c.id === 'c2').content).toBe('二');
    }
    expect(result.current.lastSavedAt).toBeTruthy();
  });

  it('保存失败进 error 态并抛错给退避重试', async () => {
    mocks.put.mockRejectedValue(new Error('net down'));
    const setSaveStatus = vi.fn();
    const { result } = renderHook(() => useChapterSave(baseProps({ setSaveStatus })));
    await act(async () => {
      await expect(result.current.handleSave()).rejects.toThrow('net down');
    });
    expect(setSaveStatus).toHaveBeenCalledWith('error');
    expect(result.current.saveStatusRef.current).toBe('error');
  });

  it('正文未加载完（loadedChapterId 不符）时保存被挡，空编辑器不覆写服务端', async () => {
    mocks.put.mockResolvedValue({});
    const { result } = renderHook(() => useChapterSave(baseProps({
      editor: makeEditor('<p></p>'),
      loadedChapterId: null,
    })));
    // 有未保存改动却存不了必须抛错（切章守卫靠 catch 停在原地），且绝不落盘
    await act(async () => {
      await expect(result.current.handleSave()).rejects.toThrow('正文尚未加载完成');
    });
    expect(mocks.put).not.toHaveBeenCalled();
  });

  it('pagehide 时 keepalive PUT 带最新未保存快照', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal('fetch', fetchMock);
    mocks.put.mockResolvedValue({});
    const { unmount } = renderHook(() => useChapterSave(baseProps({
      editor: makeEditor('<p>离开前的新字</p>'),
    })));
    act(() => { window.dispatchEvent(new Event('pagehide')); });
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/novel/n1/chapters/c1',
      expect.objectContaining({ method: 'PUT', keepalive: true }),
    );
    expect(fetchMock.mock.calls[0][1].body).toContain('离开前的新字');
    unmount();
    vi.unstubAllGlobals();
  });

  it('未关联作品且有未保存改动：抛错让切章守卫停在原地，不静默放行', async () => {
    const setSaveStatus = vi.fn();
    const { result } = renderHook(() => useChapterSave(baseProps({
      setSaveStatus, localNovelId: '', novelId: undefined, currentNovelId: undefined,
    })));
    await act(async () => {
      await expect(result.current.handleSave()).rejects.toThrow('未关联作品');
    });
    expect(setSaveStatus).toHaveBeenCalledWith('error');
    expect(mocks.put).not.toHaveBeenCalled();
  });

  it('pagehide keepalive 带鉴权头（远程/LAN 不被 401 挡下）', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal('fetch', fetchMock);
    localStorage.setItem('token', 'tok-test');
    sessionStorage.setItem('lizuihaoshi_mobile_token', 'pin-test');
    mocks.put.mockResolvedValue({});
    const { unmount } = renderHook(() => useChapterSave(baseProps({
      editor: makeEditor('<p>鉴权兜底</p>'),
    })));
    act(() => { window.dispatchEvent(new Event('pagehide')); });
    const headers = fetchMock.mock.calls[0][1].headers;
    expect(headers.Authorization).toBe('Bearer tok-test');
    expect(headers['X-Libai-Pin']).toBe('pin-test');
    unmount();
    localStorage.removeItem('token');
    sessionStorage.removeItem('lizuihaoshi_mobile_token');
    vi.unstubAllGlobals();
  });
});

describe('P0-1 空章保存守卫', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.incrementalDiscovery.mockResolvedValue({ data: {} });
    mocks.storeState.chapters = [
      { id: 'c1', novelId: 'n1', title: '第一章', content: '<p>原正文三百字</p>', wordCount: 296 },
    ];
  });

  it('正文清空后自动保存弹确认，取消则不落盘且同版本不再弹窗', async () => {
    mocks.put.mockResolvedValue({});
    mocks.modalConfirm.mockImplementation((opts: any) => opts.onCancel());
    const { result } = renderHook(() => useChapterSave(baseProps({ editor: makeEditor('<p></p>') })));
    await act(async () => {
      await expect(result.current.handleSave({ source: 'auto' })).rejects.toMatchObject({ name: 'EmptyChapterSaveBlocked' });
    });
    expect(mocks.modalConfirm).toHaveBeenCalledTimes(1);
    expect(mocks.put).not.toHaveBeenCalled();
    // 同一内容版本的自动保存重试：直接暂停，不反复弹窗、不落盘
    await act(async () => {
      await expect(result.current.handleSave({ source: 'auto' })).rejects.toMatchObject({ name: 'EmptyChapterSaveBlocked' });
    });
    expect(mocks.modalConfirm).toHaveBeenCalledTimes(1);
    expect(mocks.put).not.toHaveBeenCalled();
  });

  it('作者确认清空后手动保存照常落盘', async () => {
    mocks.put.mockResolvedValue({});
    mocks.modalConfirm.mockImplementation((opts: any) => opts.onOk());
    const { result } = renderHook(() => useChapterSave(baseProps({ editor: makeEditor('<p></p>') })));
    await act(async () => { await result.current.handleSave({ source: 'manual' }); });
    expect(mocks.modalConfirm).toHaveBeenCalledTimes(1);
    expect(mocks.put).toHaveBeenCalledWith('/novel/n1/chapters/c1', expect.objectContaining({ content: '<p></p>' }));
  });

  it('新建空章（服务端本就为空）保存不弹窗', async () => {
    mocks.put.mockResolvedValue({});
    mocks.storeState.chapters = [
      { id: 'c1', novelId: 'n1', title: '第一章', content: '', wordCount: 0 },
    ];
    const { result } = renderHook(() => useChapterSave(baseProps({ editor: makeEditor('<p></p>') })));
    await act(async () => { await result.current.handleSave({ source: 'auto' }); });
    expect(mocks.modalConfirm).not.toHaveBeenCalled();
    expect(mocks.put).toHaveBeenCalled();
  });
});
