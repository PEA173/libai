/**
 * T-203：界面上"数据多旧 / 更新失败 / 灵感推荐基于什么"必须说人话且说真话。
 *
 * 钉住四件事：
 *  1) 陈旧档必须写出"数据来自 X 前"（而不是安静地当新数据）；
 *  2) 过期档必须写"数据已过期（无法更新）"并给重试，不许和新鲜数据长得一样；
 *  3) 刷新失败必须挂"更新失败"，连续 3 次换中性提示（不提内部名词）；
 *  4) 灵感推荐 stale=true 时必须标"基于 X 前的榜单"，且不许出现"今日/最新趋势"这类措辞。
 */
// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';

// antd 的 Row/Col 会读断点，jsdom 里没有 matchMedia
if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}
if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

const trendMock = vi.hoisted(() => ({ value: null as any }));

vi.mock('../../../services/rankingApi', () => ({
  // 测试债收尾：CreationTrendPanel 新增的板块统计拉取，mock 缺导出会渲染即崩
  getBoardStats: async () => ({}),
  getCreationTrend: async () => trendMock.value,
  getRankingHistoryDates: async () => ({ dates: [] }),
  getRanking: async () => ({ books: [], total: 0 }),
  getSyncConfig: async () => ({}),
  updateSyncConfig: async () => ({}),
  triggerSyncNow: async () => ({ success: true, message: '' }),
  getSyncStatus: async () => ({}),
  getSyncProgress: async () => ({ isRunning: false, total: 0, completed: 0, success: 0, failed: 0, skipped: 0, phase: 'idle', current_category: '', started_at: null }),
  clearRankingCache: () => {},
}));

import RankingSyncStamp from '../RankingSyncStamp';
import CreationTrendPanel from '../CreationTrendPanel';
import { useRankingStore } from '../../../stores/useRankingStore';

const agoIso = (ms: number) => new Date(Date.now() - ms).toISOString();

const baseState = {
  _hasHydrated: true,
  selectedPlatform: 'fanqie',
  selectedChannel: 'fanqie-male-read',
  dataTier: 'unknown' as const,
  dataAsOf: null as string | null,
  lastSyncTime: null as string | null,
  fetchedAt: null as string | null,
  lastFullSyncAt: null as string | null,
  lastSyncError: null as string | null,
  consecutiveSyncFailures: 0,
  consecutiveFetchFailures: 0,
  lastFetchFailedAt: null as string | null,
  isBackgroundRefreshing: false,
};

beforeEach(() => {
  trendMock.value = null;
  useRankingStore.setState({ ...baseState });
});

afterEach(() => {
  cleanup();
});

describe('T-203 三档在界面上必须长得不一样', () => {
  it('新鲜档不打任何"陈旧/过期"标记', () => {
    useRankingStore.setState({ dataTier: 'fresh', dataAsOf: agoIso(5 * 60 * 1000) });
    render(<RankingSyncStamp />);
    expect(screen.queryByText(/数据来自/)).toBeNull();
    expect(screen.queryByText(/数据已过期/)).toBeNull();
    expect(screen.queryByText('更新失败')).toBeNull();
  });

  it('陈旧档（2 小时）显示"数据来自 2 小时前"', () => {
    useRankingStore.setState({ dataTier: 'stale', dataAsOf: agoIso(2 * 60 * 60 * 1000), isBackgroundRefreshing: true });
    render(<RankingSyncStamp />);
    expect(screen.getByText(/数据来自 2 小时前/)).toBeInTheDocument();
    expect(screen.getByText(/正在自动更新/)).toBeInTheDocument();
  });

  it('过期重试先刷榜单、再重新生成风向标，不许只刷榜单书籍', async () => {
    const order: string[] = [];
    useRankingStore.setState({
      dataTier: 'expired',
      dataAsOf: agoIso(25 * 60 * 60 * 1000),
      fetchRankingData: async () => { order.push('ranking'); },
    } as any);
    render(<RankingSyncStamp onRetryTrend={async () => { order.push('trend'); }} />);
    fireEvent.click(screen.getAllByText(/重\s*试/)[0]);
    await waitFor(() => expect(order).toEqual(['ranking', 'trend']));
  });

  it('过期档（25 小时）显示"数据已过期（无法更新）"+ 重试', () => {
    useRankingStore.setState({ dataTier: 'expired', dataAsOf: agoIso(25 * 60 * 60 * 1000) });
    render(<RankingSyncStamp />);
    expect(screen.getByText(/数据已过期（无法更新）/)).toBeInTheDocument();
    // antd 默认按钮会把「重试」两个字中间插一个空格，按文本宽松匹配
    expect(screen.getAllByText(/重\s*试/).length).toBeGreaterThan(0);
  });
});

describe('T-203 刷新失败不许静默', () => {
  it('失败一次：挂"更新失败"并说明显示的是上次数据', () => {
    useRankingStore.setState({
      dataTier: 'stale',
      dataAsOf: agoIso(2 * 60 * 60 * 1000),
      consecutiveFetchFailures: 1,
      lastFetchFailedAt: agoIso(60 * 1000),
    });
    render(<RankingSyncStamp />);
    expect(screen.getByText('更新失败')).toBeInTheDocument();
    expect(screen.getAllByText(/重\s*试/).length).toBeGreaterThan(0);
  });

  it('连续 3 次失败：换成中性提示（不出现内部名词/错误码）', () => {
    useRankingStore.setState({
      dataTier: 'stale',
      dataAsOf: agoIso(2 * 60 * 60 * 1000),
      consecutiveFetchFailures: 3,
      lastFetchFailedAt: agoIso(60 * 1000),
    });
    render(<RankingSyncStamp />);
    expect(screen.getByText(/多次更新失败，界面显示的是上次成功取到的数据，请稍后再试/)).toBeInTheDocument();
    expect(screen.queryByText(/playwright|endpoint|500/i)).toBeNull();
  });

  it('调度器连续失败：显示"上次同步"与"连续失败 N 次"', () => {
    useRankingStore.setState({
      lastFullSyncAt: agoIso(8 * 60 * 60 * 1000),
      lastSyncError: '站点限流',
      consecutiveSyncFailures: 3,
    });
    render(<RankingSyncStamp />);
    expect(screen.getByText(/上次同步：8 小时前/)).toBeInTheDocument();
    expect(screen.getByText('连续失败 3 次')).toBeInTheDocument();
  });
});

describe('T-203 h) 灵感推荐不许吃旧缓存当"今日"', () => {
  const staleTrend = (stale: boolean) => ({
    success: true,
    source: 'llm',
    data_as_of: '2025-01-01',
    stale,
    stale_reason: stale ? 'stale_snapshot' : null,
    snapshot_at: stale ? agoIso(3 * 24 * 60 * 60 * 1000) : agoIso(5 * 60 * 1000),
    hot_terms: [{ term: '热词A', why: '原因', evidence: '证据' }],
    headline: '市场判断',
    thesis: '论点',
    reader_emotion: '读者情绪',
    market_opportunity: '赛道机会',
    writing_advice: ['建议'],
    risk_alerts: ['风险'],
    inspirations: [{ title: '灵感甲', protagonist: '主角', mechanism: '机制', tags: ['标签'] }],
  });

  it('stale=true ⇒ 标注"基于 X 前的榜单快照"，且不再自称"今日创作风向标"', async () => {
    trendMock.value = staleTrend(true);
    // 测试债收尾：CreationTrendPanel 现在含 useNavigate（走势跳转），渲染须有 Router 上下文
    render(
      <MemoryRouter>
        <CreationTrendPanel platform="fanqie" rankType="阅读榜" gender="male" category="传统玄幻" />
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByText('创作风向标（历史快照）')).toBeInTheDocument());
    expect(screen.getByText(/基于 3 天前的榜单快照/)).toBeInTheDocument();
    expect(screen.getByText('数据过期')).toBeInTheDocument();
    // 最关键的禁令：不许出现"今日 / 最新趋势"这类把人骗过去的措辞
    expect(screen.queryByText('今日创作风向标')).toBeNull();
    expect(screen.queryByText(/最新趋势/)).toBeNull();
    // 灵感本身仍可见（标注而非不可用），但已被明确标注来源时间
    expect(screen.getByText('灵感甲')).toBeInTheDocument();
  });

  it('stale=false ⇒ 正常显示"今日创作风向标"，没有过期标注', async () => {
    trendMock.value = staleTrend(false);
    // 测试债收尾：CreationTrendPanel 现在含 useNavigate（走势跳转），渲染须有 Router 上下文
    render(
      <MemoryRouter>
        <CreationTrendPanel platform="fanqie" rankType="阅读榜" gender="male" category="传统玄幻" />
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByText('今日创作风向标')).toBeInTheDocument());
    expect(screen.queryByText(/基于 .*的榜单快照/)).toBeNull();
    expect(screen.queryByText('数据过期')).toBeNull();
  });
});
