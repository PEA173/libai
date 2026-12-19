// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';

const testState = vi.hoisted(() => ({
  autoSave: true,
  autoSaveInterval: 100,
  setSaving: vi.fn(),
  setLastSavedAt: vi.fn(),
}));

vi.mock('../../stores', () => ({
  useSettingsStore: () => ({
    autoSave: testState.autoSave,
    autoSaveInterval: testState.autoSaveInterval,
  }),
  useUIStore: () => ({
    setSaving: testState.setSaving,
    setLastSavedAt: testState.setLastSavedAt,
  }),
}));

vi.mock('../../utils/idb', () => ({
  put: vi.fn().mockResolvedValue(undefined),
  STORES: { CHAPTERS: 'chapters' },
}));

import { useAutoSave } from '../useAutoSave';

describe('useAutoSave', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    testState.autoSave = true;
    testState.autoSaveInterval = 100;
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('keeps the pending autosave timer through unrelated rerenders', async () => {
    const saveCallback = vi.fn().mockResolvedValue(undefined);
    const { rerender } = renderHook(
      ({ revision }) => useAutoSave(saveCallback, [revision]),
      { initialProps: { revision: 0 } },
    );

    rerender({ revision: 1 });

    // Simulate editor/store rerenders while the same dirty state is still pending.
    for (let i = 0; i < 4; i += 1) {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(20);
      });
      rerender({ revision: 1 });
    }

    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });

    expect(saveCallback).toHaveBeenCalledTimes(1);
  });

  it('does not autosave when disabled and clears a pending timer on unmount', async () => {
    testState.autoSave = false;
    const saveCallback = vi.fn().mockResolvedValue(undefined);
    const { rerender, unmount } = renderHook(
      ({ revision }) => useAutoSave(saveCallback, [revision]),
      { initialProps: { revision: 0 } },
    );

    rerender({ revision: 1 });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(200);
    });
    expect(saveCallback).not.toHaveBeenCalled();

    testState.autoSave = true;
    rerender({ revision: 2 });
    unmount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(200);
    });
    expect(saveCallback).not.toHaveBeenCalled();
  });
});


describe('useAutoSave P0-1 丢稿三件套', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    testState.autoSave = true;
    testState.autoSaveInterval = 100;
    vi.clearAllMocks();
  });
  afterEach(() => { vi.useRealTimers(); });

  it('连续打字 maxWait 必存：间隔一直被重置也到点落盘', async () => {
    const saveCallback = vi.fn().mockResolvedValue(undefined);
    const { rerender } = renderHook(
      ({ revision }) => useAutoSave(saveCallback, ['unsaved', revision], undefined, { maxWaitMs: 300 }),
      { initialProps: { revision: 0 } },
    );
    // 每 90ms 打一次字（<100ms 间隔），旧实现定时器永被重置、一次不存
    for (let i = 1; i <= 4; i += 1) {
      await act(async () => { await vi.advanceTimersByTimeAsync(90); });
      rerender({ revision: i });
    }
    expect(saveCallback).toHaveBeenCalled();
  });

  it('SPA 导航离开（卸载）时 flush 未保存改动', async () => {
    const saveCallback = vi.fn().mockResolvedValue(undefined);
    const { rerender, unmount } = renderHook(
      ({ revision }) => useAutoSave(saveCallback, ['unsaved', revision]),
      { initialProps: { revision: 0 } },
    );
    rerender({ revision: 1 });
    unmount();
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(saveCallback).toHaveBeenCalledTimes(1);
  });

  it('IDB 草稿先于服务端保存写入且标 _offlineModified，成功后清除标记', async () => {
    const { put } = await import('../../utils/idb');
    const order: string[] = [];
    (put as any).mockImplementation(async (_s: string, data: any) => { order.push(`idb:${data._offlineModified}`); });
    const saveCallback = vi.fn().mockImplementation(async () => { order.push('server'); });
    const getPersist = () => ({ id: 'c1', content: '<p>x</p>', title: 't', novelId: 'n1', updatedAt: new Date().toISOString() });
    const { result } = renderHook(() => useAutoSave(saveCallback, ['unsaved', 1], getPersist));
    await act(async () => { await result.current.save(); });
    expect(order).toEqual(['idb:true', 'server', 'idb:false']);
  });

  it('保存失败退避重试：2s 后自动再试，成功为止', async () => {
    const saveCallback = vi.fn()
      .mockRejectedValueOnce(new Error('net down'))
      .mockResolvedValue(undefined);
    const { rerender } = renderHook(
      ({ revision }) => useAutoSave(saveCallback, ['unsaved', revision]),
      { initialProps: { revision: 0 } },
    );
    rerender({ revision: 1 });
    await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    expect(saveCallback).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(saveCallback).toHaveBeenCalledTimes(2);
  });
});
