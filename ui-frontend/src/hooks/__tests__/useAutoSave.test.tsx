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

