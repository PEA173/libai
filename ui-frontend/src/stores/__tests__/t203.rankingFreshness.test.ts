/**
 * T-203：扫榜三档新鲜度的纯前端契约（不打真实网络）。
 *
 * 修之前的病根就一行（useRankingStore:404）：
 *   hasFreshCache = Date.now() - new Date(cached.timestamp).getTime() < 24h
 * ⇒ 24 小时内一律当"新鲜"直接渲染，后台刷新失败也照样安静地展示旧数据。
 *
 * 下面的用例分别钉住：新鲜不打扰 / 陈旧必须标注并自动刷新 / 过期不许当正常数据 /
 * 刷新失败保留旧数据且不许更新 fetchedAt / 连续三次失败可数。
 */
// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const getRankingMock = vi.hoisted(() => ({ impl: null as null | (() => Promise<any>), calls: [] as any[] }));

vi.mock('../../services/rankingApi', () => ({
  getRanking: (...args: any[]) => {
    getRankingMock.calls.push(args);
    const impl = getRankingMock.impl;
    if (!impl) throw new Error('测试没有安排 getRanking 的行为');
    return impl();
  },
  getSyncConfig: async () => ({}),
  updateSyncConfig: async () => ({}),
  triggerSyncNow: async () => ({ success: true, message: '' }),
  getSyncStatus: async () => ({}),
  getSyncProgress: async () => ({ isRunning: false, total: 0, completed: 0, success: 0, failed: 0, skipped: 0, phase: 'idle', current_category: '', started_at: null }),
  clearRankingCache: () => {},
}));

import {
  useRankingStore,
  classifyRankingTier,
  RANKING_FRESH_WINDOW_MS,
  RANKING_EXPIRE_WINDOW_MS,
} from '../useRankingStore';

const CATEGORY = '玄幻脑洞';
const CACHE_KEY = `fanqie-fanqie-male-read-${CATEGORY}`;

const oneBook = (over: Record<string, any> = {}) => ({
  id: 'fanqie_1',
  rank: 1,
  name: '测试书',
  author: '测试作者',
  category: CATEGORY,
  wordCount: '100万',
  status: '连载中' as const,
  platform: 'fanqie',
  readCount: 100,
  rankChange: 0,
  heatTrend: 'stable' as const,
  lastChapter: '第1章',
  coverUrl: '',
  tags: [],
  lastUpdated: '',
  ...over,
});

const backendBook = (over: Record<string, any> = {}) => ({
  id: 'fanqie_2',
  bookId: '2',
  rank: 1,
  name: '后端书',
  author: '作者',
  category: CATEGORY,
  words: 200000,
  status: '连载中',
  platform: 'fanqie',
  heat: 10,
  heatTrend: 'up',
  weeklyClicks: 0,
  collectionCount: 0,
  rating: 0,
  tags: [],
  description: '',
  coverUrl: '',
  ...over,
});

const agoIso = (ms: number) => new Date(Date.now() - ms).toISOString();

function seedCache(ageMs: number) {
  useRankingStore.setState({
    _hasHydrated: true,
    selectedPlatform: 'fanqie',
    selectedChannel: 'fanqie-male-read',
    selectedSubCategory: CATEGORY,
    rankedBooks: [],
    dataAsOf: agoIso(ageMs),
    dataIsFresh: false,
    dataTier: 'unknown',
    fetchedAt: null,
    backendStale: false,
    backendStaleReason: null,
    consecutiveFetchFailures: 0,
    lastFetchFailedAt: null,
    lastError: null,
    isLoading: false,
    isBackgroundRefreshing: false,
    rankingCache: {
      [CACHE_KEY]: {
        data: [oneBook()],
        timestamp: agoIso(ageMs),
        asOf: agoIso(ageMs),
        isFresh: false,
      },
    },
  });
}

beforeEach(() => {
  getRankingMock.impl = null;
  getRankingMock.calls = [];
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('T-203 三档分档函数', () => {
  it('20 分钟 = 新鲜；2 小时 = 陈旧；25 小时 = 过期；时间不可解析 = unknown', () => {
    const now = Date.now();
    expect(classifyRankingTier(agoIso(20 * 60 * 1000), now)).toBe('fresh');
    expect(classifyRankingTier(agoIso(2 * 60 * 60 * 1000), now)).toBe('stale');
    expect(classifyRankingTier(agoIso(25 * 60 * 60 * 1000), now)).toBe('expired');
    expect(classifyRankingTier(null, now)).toBe('unknown');
    expect(classifyRankingTier('不是时间', now)).toBe('unknown');
    // 边界：正好 30 分钟已经不是新鲜，正好 24 小时还没过期（用 now 换算，避免毫秒漂移）
    const at = (age: number) => new Date(now - age).toISOString();
    expect(classifyRankingTier(at(RANKING_FRESH_WINDOW_MS), now)).toBe('stale');
    expect(classifyRankingTier(at(RANKING_FRESH_WINDOW_MS - 1), now)).toBe('fresh');
    expect(classifyRankingTier(at(RANKING_EXPIRE_WINDOW_MS), now)).toBe('stale');
    expect(classifyRankingTier(at(RANKING_EXPIRE_WINDOW_MS + 1000), now)).toBe('expired');
  });
});

describe('T-203 严格实时拉取：不消费预存离线缓存', () => {
  it('即使 rankingCache 存在旧数据，仍清空列表并直接向后端拉取实时数据，且不写回离线缓存', async () => {
    seedCache(20 * 60 * 1000);
    let resolveApi: (v: any) => void = () => {};
    getRankingMock.impl = () => new Promise((res) => { resolveApi = res; });

    const pending = useRankingStore.getState().fetchRankingData('fanqie', 'fanqie-male-read');

    const loadingState = useRankingStore.getState();
    expect(loadingState.rankedBooks).toHaveLength(0);
    expect(loadingState.isLoading).toBe(true);
    expect(getRankingMock.calls.length).toBe(1);

    resolveApi({ books: [backendBook()], total: 1, isFresh: true, dataAsOf: new Date().toISOString(), stale: false, stale_reason: null });
    await pending;

    const doneState = useRankingStore.getState();
    expect(doneState.dataTier).toBe('fresh');
    expect(doneState.rankedBooks).toHaveLength(1);
    expect(doneState.rankingCache[CACHE_KEY]).toBeUndefined();
  });

  it('请求失败时不展示旧缓存（清空列表），累加连续失败计数且不刷新 fetchedAt', async () => {
    const before = agoIso(2 * 60 * 60 * 1000);
    seedCache(2 * 60 * 60 * 1000);
    useRankingStore.setState({ fetchedAt: before });
    getRankingMock.impl = () => Promise.reject(new Error('Network Error'));

    await useRankingStore.getState().fetchRankingData('fanqie', 'fanqie-male-read');

    const s = useRankingStore.getState();
    expect(s.rankedBooks).toHaveLength(0);
    expect(s.consecutiveFetchFailures).toBe(1);
    expect(s.lastFetchFailedAt).toBeTruthy();
    expect(s.fetchedAt).toBe(before);
    expect(s.lastError).toContain('Network Error');
  });

  it('连续 3 次失败计数到 3；成功一次即清零', async () => {
    seedCache(2 * 60 * 60 * 1000);
    getRankingMock.impl = () => Promise.reject(new Error('timeout'));

    for (let i = 0; i < 3; i += 1) {
      await useRankingStore.getState().fetchRankingData('fanqie', 'fanqie-male-read');
    }

    expect(useRankingStore.getState().consecutiveFetchFailures).toBe(3);
    expect(useRankingStore.getState().rankedBooks).toHaveLength(0);

    getRankingMock.impl = () => Promise.resolve({
      books: [backendBook()], total: 1, isFresh: true, dataAsOf: new Date().toISOString(), stale: false,
    });
    await useRankingStore.getState().fetchRankingData('fanqie', 'fanqie-male-read');
    expect(useRankingStore.getState().consecutiveFetchFailures).toBe(0);
    expect(useRankingStore.getState().lastFetchFailedAt).toBeNull();
  });
});

describe('T-203 后端 stale=true ⇒ 前端不得当新鲜数据（质量环 P0-3：也不得藏成空榜）', () => {
  it('响应带 stale=true 时：tier=expired、书目保留展示、且不写进"看起来新鲜"的缓存', async () => {
    useRankingStore.setState({
      _hasHydrated: true,
      selectedPlatform: 'fanqie',
      selectedChannel: 'fanqie-male-read',
      selectedSubCategory: CATEGORY,
      rankedBooks: [],
      rankingCache: {},
      dataTier: 'unknown',
      consecutiveFetchFailures: 0,
      lastFetchFailedAt: null,
    });
    getRankingMock.impl = () => Promise.resolve({
      books: [backendBook()],
      total: 1,
      isFresh: false,
      dataAsOf: null,
      stale: true,
      stale_reason: 'stale_snapshot',
    });

    await useRankingStore.getState().fetchRankingData('fanqie', 'fanqie-male-read');

    const s = useRankingStore.getState();
    expect(s.dataTier).toBe('expired');
    expect(s.backendStale).toBe(true);
    expect(s.backendStaleReason).toBe('stale_snapshot');
    // 已有快照保留展示（过期横幅明示），不再清空成「这个榜还没有数据」
    expect(s.rankedBooks).toHaveLength(1);
    expect(s.lastError).toContain('数据已过期');
    expect(s.rankingCache[CACHE_KEY]).toBeUndefined();
  });
});
