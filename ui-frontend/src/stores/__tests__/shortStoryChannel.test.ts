// @vitest-environment jsdom
/**
 * 番茄短故事频道契约：
 * - 频道必须与「女频阅读榜 / 男频阅读榜」同级挂在 fanqie 下；
 * - 请求必须透传 rank_type=短故事、gender=short，后端才会走 App 短故事上游。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const calls: any[][] = [];

vi.mock('../../services/rankingApi', () => ({
  getRanking: (...args: any[]) => {
    calls.push(args);
    return Promise.resolve({ books: [], total: 0 });
  },
  getSyncConfig: async () => ({}),
  updateSyncConfig: async () => ({}),
  triggerSyncNow: async () => ({ success: true, message: '' }),
  getSyncStatus: async () => ({}),
  getSyncProgress: async () => ({
    isRunning: false, total: 0, completed: 0, success: 0, failed: 0,
    skipped: 0, phase: 'idle', current_category: '', started_at: null,
  }),
  clearRankingCache: () => {},
}));

import { useRankingStore } from '../useRankingStore';

beforeEach(() => {
  calls.length = 0;
  useRankingStore.setState({
    _hasHydrated: true,
    rankedBooks: [],
    rankingCache: {},
    loadingStates: {},
    selectedSubCategory: '婚姻家庭',
    lastError: null,
  });
});

describe('番茄短故事频道', () => {
  it('作为与四个长篇频道同级的频道挂载，并使用真实短故事标签', () => {
    const fanqie = useRankingStore.getState().platforms.find((p) => p.id === 'fanqie');
    expect(fanqie).toBeTruthy();
    const channel = fanqie!.channels.find((c) => c.id === 'fanqie-short-story');
    expect(channel).toBeTruthy();
    expect(channel!.name).toBe('短故事');
    expect(channel!.gender).toBe('short');
    expect(channel!.rankType).toBe('短故事');
    expect(channel!.subCategories.some((c) => c.name === '婚姻家庭')).toBe(true);
    expect(channel!.subCategories.some((c) => c.name === '男生生活')).toBe(true);
  });

  it('fetchRankingData 透传 rank_type=短故事 & gender=short', async () => {
    await useRankingStore.getState().fetchRankingData('fanqie', 'fanqie-short-story');
    expect(calls.length).toBe(1);
    expect(calls[0][0]).toBe('fanqie');
    expect(calls[0][1]).toBe('短故事');
    expect(calls[0][2]).toBe('婚姻家庭');
    expect(calls[0][3]).toBe('short');
  });
});
