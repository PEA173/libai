/**
 * T-222：「样本不足」是假警报。
 *
 * 用户原话「为什么还是样本不足？」——截图里数据还没到（骨架屏在转），徽标已经写着
 * 「样本不足」，而该分类在榜 60 本。老代码 sourceLabel() 把"来源不明"一律渲染成
 * 「样本不足」，属于 B 类（状态撒谎）。
 *
 * 本文件钉住的四件事：
 *  a) loading（数据未到）⇒ DOM 里不出现「样本不足」（本次事故的直接回归）；
 *  b) available=false + too_few_samples ⇒「样本不足（3/20 本）」，计数与阈值来自后端；
 *  c) available=true 的 source=llm / heuristic ⇒「AI 生成」/「本地兜底」；
 *  d) ai_not_configured ⇒ 人话"未接入 AI"，且不含"样本不足"；
 *  e) upstream_failed ⇒ 中性人话 + 可重试；
 *  g) 时间戳不含微秒；h) 「上次同步 X 前」仍在。
 */
// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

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

const trendMock = vi.hoisted(() => ({ value: null as any, pending: null as any }));

vi.mock('../../../services/rankingApi', () => ({
  getCreationTrend: async () => (trendMock.pending ? trendMock.pending : trendMock.value),
  getRankingHistoryDates: async () => ({ dates: [] }),
  getRanking: async () => ({ books: [], total: 0 }),
  getSyncConfig: async () => ({}),
  updateSyncConfig: async () => ({}),
  triggerSyncNow: async () => ({ success: true, message: '' }),
  getSyncStatus: async () => ({}),
  getSyncProgress: async () => ({ isRunning: false, total: 0, completed: 0, success: 0, failed: 0, skipped: 0, phase: 'idle', current_category: '', started_at: null }),
  // 测试债收尾：CreationTrendPanel 新增板块统计拉取（getBoardStats），mock 缺导出会让
  // 渲染即崩、整文件 13 项连坐——补空实现（本文件不验板块统计本身）
  getBoardStats: async () => ({}),
  clearRankingCache: () => {},
}));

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

const renderPanel = (props: Record<string, unknown> = {}) => render(
  <CreationTrendPanel platform="fanqie" rankType="阅读榜" gender="male" category="西方奇幻" {...props} />,
);

/** 一份"后端说不可用"的响应 */
const unavailable = (reason: string, extra: Record<string, unknown> = {}) => ({
  success: false,
  available: false,
  sample_count: 3,
  min_sample: 20,
  unavailable_reason: reason,
  source: 'empty',
  data_as_of: '2026-10-30',
  ...extra,
});

beforeEach(() => {
  trendMock.value = null;
  trendMock.pending = null;
  useRankingStore.setState({ ...baseState });
});

afterEach(() => {
  cleanup();
});

describe('T-222 a) 数据没到 ≠ 样本不足', () => {
  it('loading 期间 DOM 里不出现「样本不足」，徽标只说"生成中"', async () => {
    trendMock.pending = new Promise(() => { /* 永不返回：模拟数据未到 */ });
    renderPanel();
    // 骨架屏在
    await waitFor(() => expect(document.querySelector('.ant-skeleton')).not.toBeNull());
    expect(screen.queryByText(/样本不足/)).toBeNull();
    expect(screen.getByText('生成中…')).toBeInTheDocument();
  });

  it('首帧（还没有任何响应）也不许出现「样本不足」', () => {
    trendMock.pending = new Promise(() => {});
    renderPanel();
    expect(screen.queryByText(/样本不足/)).toBeNull();
  });
});

describe('T-222 b) 真样本不足必须带真实计数与阈值', () => {
  it('available=false + too_few_samples + 3/20 ⇒「样本不足（3/20 本）」', async () => {
    trendMock.value = unavailable('too_few_samples', { sample_count: 3, min_sample: 20 });
    renderPanel();
    await waitFor(() => expect(screen.getByText('样本不足（3/20 本）')).toBeInTheDocument());
    // 原因说清、并且给的是"先同步更多榜单"这类可执行的话
    expect(screen.getByText(/这个分类在榜的书太少/)).toBeInTheDocument();
  });

  it('计数换成 7/20 时文案跟着变（不是写死的）', async () => {
    trendMock.value = unavailable('too_few_samples', { sample_count: 7, min_sample: 20 });
    renderPanel();
    await waitFor(() => expect(screen.getByText('样本不足（7/20 本）')).toBeInTheDocument());
  });
});

describe('T-222 c) 已生成时按来源标注', () => {
  const ready = (source: string) => ({
    success: true,
    available: true,
    sample_count: 60,
    min_sample: 20,
    unavailable_reason: null,
    source,
    data_as_of: '2026-10-25',
    headline: '市场判断',
    thesis: '论点',
    hot_terms: [{ term: '热词A', why: '原因', evidence: '证据' }],
    inspirations: [],
  });

  it('source=llm ⇒「AI 生成」', async () => {
    trendMock.value = ready('llm');
    renderPanel();
    await waitFor(() => expect(screen.getByText('AI 生成')).toBeInTheDocument());
    expect(screen.queryByText(/样本不足/)).toBeNull();
  });

  it('source=heuristic ⇒「本地兜底」', async () => {
    trendMock.value = ready('heuristic');
    renderPanel();
    await waitFor(() => expect(screen.getByText('本地兜底')).toBeInTheDocument());
    expect(screen.queryByText(/样本不足/)).toBeNull();
  });

  it('来源未标注（老响应）⇒ 不贴任何来源徽标，更不许说样本不足', async () => {
    const legacy = ready('heuristic');
    delete (legacy as any).source;
    delete (legacy as any).available;
    trendMock.value = legacy;
    renderPanel();
    await waitFor(() => expect(screen.getByText('今日创作风向标')).toBeInTheDocument());
    expect(screen.queryByText('AI 生成')).toBeNull();
    expect(screen.queryByText('本地兜底')).toBeNull();
    expect(screen.queryByText(/样本不足/)).toBeNull();
  });
});

describe('T-222 d/e) 其它不可用原因各说一句人话', () => {
  it('ai_not_configured ⇒「未接入 AI」，且不含"样本不足"', async () => {
    trendMock.value = unavailable('ai_not_configured', { sample_count: 60, min_sample: 20 });
    renderPanel();
    await waitFor(() => expect(screen.getByText('未接入 AI')).toBeInTheDocument());
    expect(screen.queryByText(/样本不足/)).toBeNull();
    expect(screen.getByText(/还没接入 AI 通道/)).toBeInTheDocument();
  });

  it('upstream_failed ⇒ 中性人话 + 可重试', async () => {
    trendMock.value = unavailable('upstream_failed', { sample_count: 60, min_sample: 20 });
    renderPanel();
    await waitFor(() => expect(screen.getByText('榜单取数失败')).toBeInTheDocument());
    expect(screen.queryByText(/样本不足/)).toBeNull();
    expect(screen.getByText(/这次没取到榜单数据，请稍后再试/)).toBeInTheDocument();
    expect(screen.getAllByText(/重\s*试/).length).toBeGreaterThan(0);
  });

  it('structure_changed ⇒ 单独一句，不混进"样本不足"', async () => {
    trendMock.value = unavailable('structure_changed', { sample_count: 60, min_sample: 20 });
    renderPanel();
    await waitFor(() => expect(screen.getByText('榜单存档异常')).toBeInTheDocument());
    expect(screen.queryByText(/样本不足/)).toBeNull();
  });

  it('empty_corpus ⇒ 说"暂无榜单数据"，与"样本不足"不同', async () => {
    trendMock.value = unavailable('empty_corpus', { sample_count: 0, min_sample: 20 });
    renderPanel();
    await waitFor(() => expect(screen.getByText('暂无榜单数据')).toBeInTheDocument());
    expect(screen.queryByText(/样本不足/)).toBeNull();
  });
});

describe('T-222 g/h) 时间戳与相对时间', () => {
  it('标题旁的时间不显示微秒', async () => {
    trendMock.value = {
      success: true,
      available: true,
      source: 'heuristic',
      data_as_of: '2026-10-30',
      hot_terms: [],
    };
    renderPanel({ dataAsOf: '2026-10-30T06:12:14.980850' });
    await waitFor(() => expect(screen.getByText(/2026-10-30 06:12/)).toBeInTheDocument());
    // 6 位小数一律不许出现
    expect(screen.queryByText(/\d{2}:\d{2}:\d{2}\.\d{6}/)).toBeNull();
    expect(screen.queryByText(/980850/)).toBeNull();
  });

  it('「上次同步 X 前」仍然在', async () => {
    useRankingStore.setState({ lastFullSyncAt: agoIso(8 * 60 * 60 * 1000) });
    trendMock.pending = new Promise(() => {});
    renderPanel();
    await waitFor(() => expect(screen.getByText(/上次同步：8 小时前/)).toBeInTheDocument());
  });
});
