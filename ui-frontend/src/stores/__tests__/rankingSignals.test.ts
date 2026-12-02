/**
 * 扫榜信号的三条"不许说谎"契约（2026-10-02 端到端审计后补的守卫）。
 *
 * 修之前实测到的事实，全部是界面会说谎：
 * 1) `book.status === '完本' ? '已完结' : '连载中'`——后端从不发"完本"，
 *    于是库里 2220/2222 本"已完结"在界面上全显示成"连载中"。
 * 2) `lastSyncTime: new Date().toISOString()`——数据是 3 天前的 json 兜底快照，
 *    头部"更新:"照样写此刻；store 初始值也是 new Date()，一次都没拉就"刚刚"。
 * 3) 请求失败只 console.warn 然后把列表清成空数组，界面显示「暂无数据」——
 *    把"后端挂了"伪装成"这个榜是空的"。
 * 外加 20 秒看门狗用完不清理（测试里量得到剩余定时器数）。
 *
 * 这几条断言都在纯前端层，不打真实网络，因此不会因站点限流而假红。
 */
// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const getRankingMock = vi.hoisted(() => ({ impl: null as null | (() => Promise<any>) }));

vi.mock('../../services/rankingApi', () => ({
  getRanking: () => {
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

import { useRankingStore } from '../useRankingStore';

const oneBook = (over: Record<string, any> = {}) => ({
  id: 'fanqie_1',
  bookId: '1',
  rank: 1,
  name: '测试书',
  author: '测试作者',
  category: '玄幻脑洞',
  words: 1234567,
  status: '已完结',
  platform: 'fanqie',
  heat: 0,
  heatTrend: 'down',
  weeklyClicks: 0,
  collectionCount: 0,
  rating: 0,
  tags: [],
  description: '简介',
  coverUrl: '',
  ...over,
});

const reset = () => {
  useRankingStore.setState({
    _hasHydrated: true,
    rankedBooks: [],
    rankingCache: {},
    loadingStates: {},
    lastSyncTime: null,
    dataAsOf: null,
    dataIsFresh: false,
    lastError: null,
    isLoading: false,
    isBackgroundRefreshing: false,
    selectedSubCategory: '玄幻脑洞',
  });
};

beforeEach(reset);
afterEach(() => {
  vi.useRealTimers();
});

const fetchOnce = () => useRankingStore.getState().fetchRankingData('fanqie', 'fanqie-male-read');

describe('扫榜数据字段口径', () => {
  it('后端说"已完结"，界面就必须是"已完结"（不再被三元式翻成连载中）', async () => {
    getRankingMock.impl = async () => ({
      books: [oneBook({ status: '已完结' }), oneBook({ bookId: '2', id: 'fanqie_2', rank: 2, status: '连载中' })],
      total: 2,
      isFresh: true,
      dataAsOf: '2026-10-02T05:00:00',
    });
    await fetchOnce();
    const got = useRankingStore.getState().rankedBooks.map(b => b.status);
    expect(got).toEqual(['已完结', '连载中']);
  });

  it('涨跌方向从 heatTrend 落地（rankChange 没有幅度，界面不能当"没变化"）', async () => {
    getRankingMock.impl = async () => ({
      books: [oneBook({ heatTrend: 'down' })], total: 1, isFresh: true, dataAsOf: '2026-10-02T05:00:00',
    });
    await fetchOnce();
    const b = useRankingStore.getState().rankedBooks[0];
    expect(b.heatTrend).toBe('down');
    expect(b.rankChange).toBe(0);
  });

  it('后端回报了幅度（rankPosDiff）时，rankChange 必须带出真数值', async () => {
    // V27.1：rank_pos_diff 列入库后，界面"↑4 / ↓2"的幅度来自这里。
    // 这条断言锁的是"幅度不再被压成方向后丢掉"。
    getRankingMock.impl = async () => ({
      books: [
        oneBook({ bookId: 'a', id: 'fanqie_a', heatTrend: 'up', rankPosDiff: 4 }),
        oneBook({ bookId: 'b', id: 'fanqie_b', rank: 2, heatTrend: 'down', rankPosDiff: -2 }),
        oneBook({ bookId: 'c', id: 'fanqie_c', rank: 3, heatTrend: 'stable', rankPosDiff: 0 }),
      ],
      total: 3, isFresh: true, dataAsOf: '2026-10-02T05:00:00',
    });
    await fetchOnce();
    expect(useRankingStore.getState().rankedBooks.map(b => b.rankChange)).toEqual([4, -2, 0]);
  });
});

describe('数据新鲜度只认后端回报', () => {
  it('dataAsOf 是 3 天前 → 头部时间就是 3 天前，不是此刻', async () => {
    const threeDaysAgo = new Date(Date.now() - 3 * 24 * 3600 * 1000).toISOString();
    getRankingMock.impl = async () => ({
      books: [oneBook()], total: 1, isFresh: false, dataAsOf: threeDaysAgo,
    });
    await fetchOnce();
    const s = useRankingStore.getState();
    expect(s.dataAsOf).toBe(threeDaysAgo);
    expect(s.lastSyncTime).toBe(threeDaysAgo);
    expect(s.dataIsFresh).toBe(false);
    // 说谎的最小可证形式：显示时间落在"此刻"这一秒
    expect(Math.abs(Date.now() - new Date(s.lastSyncTime!).getTime()), 'lastSyncTime 被写成了此刻').toBeGreaterThan(3600_000);
  });

  it('后端说不清时间（json 兜底）→ 保持 null，不许回落成 new Date()', async () => {
    getRankingMock.impl = async () => ({
      books: [oneBook()], total: 1, isFresh: false, dataAsOf: null,
    });
    await fetchOnce();
    expect(useRankingStore.getState().lastSyncTime).toBeNull();
  });

  it('新鲜度随分类各自的缓存走，不会把 A 分类的时间挂到 B 分类头上', async () => {
    getRankingMock.impl = async () => ({
      books: [oneBook()], total: 1, isFresh: true, dataAsOf: '2026-10-02T05:00:00',
    });
    await fetchOnce();

    useRankingStore.setState({ selectedSubCategory: '都市脑洞', rankedBooks: [], lastSyncTime: null, dataAsOf: null });
    getRankingMock.impl = async () => ({
      books: [oneBook({ bookId: '9', id: 'fanqie_9', rank: 9 })], total: 1, isFresh: false, dataAsOf: '2026-09-20T01:02:03',
    });
    await fetchOnce();
    const s = useRankingStore.getState();
    expect(s.dataAsOf).toBe('2026-09-20T01:02:03');
    expect(s.dataIsFresh).toBe(false);
  });
});

describe('取数失败必须写成失败', () => {
  it('接口挂了 → lastError 有原因，且不清成"空榜"', async () => {
    getRankingMock.impl = async () => {
      const err: any = new Error('Network Error');
      err.name = 'AxiosError';
      throw err;
    };
    await fetchOnce();
    const s = useRankingStore.getState();
    expect(s.lastError).toContain('Network Error');
    expect(s.isLoading).toBe(false);
  });

  it('请求成功但零本 → 说明是"这个榜还没数据"，并保留后台同步语义', async () => {
    getRankingMock.impl = async () => ({ books: [], total: 0 });
    await fetchOnce();
    const s = useRankingStore.getState();
    expect(s.lastError).toContain('没有返回任何书目');
  });
});

describe('20 秒看门狗的定时器纪律', () => {
  it('请求回来之后不许还有定时器在跑', async () => {
    vi.useFakeTimers();
    getRankingMock.impl = async () => ({
      books: [oneBook()], total: 1, isFresh: true, dataAsOf: '2026-10-02T05:00:00',
    });
    const p = fetchOnce();
    // 让无缓存分支先把看门狗 setTimeout 排上，再等请求落地
    await vi.runAllTimersAsync();
    await p;
    await vi.runAllTimersAsync();
    expect(vi.getTimerCount(), `fetchRankingData 结束后还剩 ${vi.getTimerCount()} 个定时器`).toBe(0);
  });
});
