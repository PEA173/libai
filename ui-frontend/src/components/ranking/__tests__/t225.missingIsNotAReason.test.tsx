/**
 * T-225：「读不到」不许说成某个具体原因（B 类 · 状态撒谎）。
 *
 * 本文件钉住前端侧 4 处：
 *   a) 趋势接口异常 ⇒ 只说三选一（没连上 / 服务没给出结果 / 结果读不懂），
 *      绝不回显后端原文、端点串、堆栈，也不再一律说"加载失败"；
 *   b) AI 这一环没成 ⇒ 说清是哪一种（没接入 / 超时 / 报错），不埋在"本地兜底"里；
 *   d) MarketRadar：分类缺失不再写成「未知」，拆书请求体里就是空；
 *   e) RankingSyncStamp：没有记录 / 解析失败 / 确实很久以前 三态分开；
 *   g) 全仓守卫：指定文件里不再有 "缺失即结论" 的兜底写法。
 */
// @vitest-environment jsdom
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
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

const trendMock = vi.hoisted(() => ({ value: null as any, failure: null as any }));

vi.mock('../../../services/rankingApi', () => ({
  // 测试债收尾：CreationTrendPanel 新增的板块统计拉取，mock 缺导出会渲染即崩
  getBoardStats: async () => ({}),
  getCreationTrend: async () => {
    if (trendMock.failure) throw trendMock.failure;
    return trendMock.value;
  },
  getRankingHistoryDates: async () => ({ dates: [] }),
  getRanking: async () => ({ books: [], total: 0 }),
  getSyncConfig: async () => ({}),
  updateSyncConfig: async () => ({}),
  triggerSyncNow: async () => ({ success: true, message: '' }),
  getSyncStatus: async () => ({}),
  getSyncProgress: async () => ({ isRunning: false, total: 0, completed: 0, success: 0, failed: 0, skipped: 0, phase: 'idle', current_category: '', started_at: null }),
  clearRankingCache: () => {},
}));

import CreationTrendPanel from '../CreationTrendPanel';
import RankingSyncStamp from '../RankingSyncStamp';
import { useRankingStore } from '../../../stores/useRankingStore';
import { toDeconstructBook, categoryForPrompt, CATEGORY_UNLABELED } from '../../../views/market/MarketRadar';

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

const renderPanel = () => render(
  <CreationTrendPanel platform="fanqie" rankType="阅读榜" gender="male" category="西方奇幻" />,
);

beforeEach(() => {
  trendMock.value = null;
  trendMock.failure = null;
  useRankingStore.setState({ ...baseState });
});

afterEach(() => {
  cleanup();
});

/** 界面上绝不许出现的内部原文（端点 / 堆栈 / 后端 detail / 错误的"具体原因"） */
const FORBIDDEN = [
  'Traceback',
  '/api/',
  'creation-trend',
  'Internal Server Error',
  '风向标加载失败',
];

describe('T-225 a) 趋势接口异常：只说三选一，不回显后端原文', () => {
  it('网络层失败 ⇒ 「没连上服务」，且不出现端点/堆栈/后端原文', async () => {
    trendMock.failure = { isAxiosError: true, code: 'ERR_NETWORK', message: 'Network Error' };
    renderPanel();
    await waitFor(() => expect(screen.getByText(/这次没连上服务/)).toBeInTheDocument());
    const text = document.body.textContent || '';
    for (const bad of FORBIDDEN) expect(text).not.toContain(bad);
    expect(text).not.toContain('Network Error');
  });

  it('服务返回业务失败（detail 含堆栈与端点）⇒ 「服务这次没给出结果」，detail 不外泄', async () => {
    trendMock.failure = {
      response: {
        status: 500,
        data: { success: false, detail: 'Traceback: POST /api/v1/ranking/creation-trend failed' },
      },
    };
    renderPanel();
    await waitFor(() => expect(screen.getByText(/服务这次没给出结果/)).toBeInTheDocument());
    const text = document.body.textContent || '';
    for (const bad of FORBIDDEN) expect(text).not.toContain(bad);
  });

  it('返回的不是结构化结果（HTML 错误页）⇒ 「没拿到可用风向」，不冒充服务失败', async () => {
    trendMock.failure = { response: { status: 502, data: '<html>Bad Gateway</html>' } };
    renderPanel();
    await waitFor(() => expect(screen.getByText(/这次没拿到可用的风向/)).toBeInTheDocument());
    expect(document.body.textContent || '').not.toContain('Bad Gateway');
  });

  it('三类失败各自一句、互不混用（文案互不相同）', async () => {
    const copies: string[] = [];
    for (const [failure, probe] of [
      [{ isAxiosError: true, code: 'ECONNABORTED' }, /这次没连上服务/],
      [{ response: { status: 500, data: { success: false } } }, /服务这次没给出结果/],
      [{ response: { status: 200, data: 'not-json' } }, /这次没拿到可用的风向/],
    ] as Array<[any, RegExp]>) {
      cleanup();
      trendMock.failure = failure;
      renderPanel();
      const el = await waitFor(() => screen.getByText(probe));
      copies.push(el.textContent || '');
    }
    expect(new Set(copies).size).toBe(3);
  });

  it('响应说失败并且自带后端原文 ⇒ 界面一个字都不许带出来', async () => {
    trendMock.value = {
      success: false,
      message: 'Traceback: GET /api/v1/ranking/creation-trend 500 Internal Server Error',
    };
    renderPanel();
    await waitFor(() => expect(screen.getByText(/创作热词/)).toBeInTheDocument());
    const text = document.body.textContent || '';
    for (const bad of FORBIDDEN) expect(text).not.toContain(bad);
  });
});

describe('T-225 b) AI 没成要说清是哪一种', () => {
  const ready = (extra: Record<string, unknown> = {}) => ({
    success: true,
    available: true,
    sample_count: 60,
    min_sample: 20,
    unavailable_reason: null,
    source: 'heuristic',
    data_as_of: '2026-10-25',
    headline: '市场判断',
    thesis: '论点',
    hot_terms: [{ term: '热词A', why: '原因', evidence: '证据' }],
    inspirations: [],
    ...extra,
  });

  it('ai_not_configured ⇒ 说的是"没接入 AI"，仍标「本地兜底」', async () => {
    trendMock.value = ready({ ai_unavailable_reason: 'ai_not_configured' });
    renderPanel();
    await waitFor(() => expect(screen.getByText(/还没接入 AI 通道/)).toBeInTheDocument());
    expect(screen.getByText('本地兜底')).toBeInTheDocument();
  });

  it('ai_timeout ⇒ 说"没法在时限内返回"，不冒充模型报错', async () => {
    trendMock.value = ready({ ai_unavailable_reason: 'ai_timeout' });
    renderPanel();
    await waitFor(() => expect(screen.getByText(/没在时限内返回/)).toBeInTheDocument());
  });

  it('ai_error ⇒ 说"没生成成功"', async () => {
    trendMock.value = ready({ ai_unavailable_reason: 'ai_error' });
    renderPanel();
    await waitFor(() => expect(screen.getByText(/AI 没生成成功/)).toBeInTheDocument());
  });

  it('原因没标注（老响应）⇒ 一句中性话，不许自己猜一个原因', async () => {
    trendMock.value = ready();
    renderPanel();
    await waitFor(() => expect(screen.getByText('本地兜底')).toBeInTheDocument());
    expect(screen.queryByText(/还没接入 AI 通道/)).toBeNull();
    expect(screen.queryByText(/没在时限内返回/)).toBeNull();
  });
});

describe('T-225 e) RankingSyncStamp：三种时间状态必须分开', () => {
  it('真的没有记录 ⇒「暂无记录」', async () => {
    useRankingStore.setState({ lastFullSyncAt: null });
    render(<RankingSyncStamp />);
    // T-242：状态条进页面会先拉一次同步状态；「暂无记录」只有拉到了才敢说
    // （未回前是不确定态，见 t242 的 b 组），所以这里等它落地。
    expect(await screen.findByText(/上次同步：暂无记录/)).toBeInTheDocument();
  });

  it('有记录但解析失败 ⇒「记录时间读不出来」，不许说成没记录', () => {
    useRankingStore.setState({ lastFullSyncAt: '不是时间' });
    render(<RankingSyncStamp />);
    expect(screen.getByText(/上次同步：记录时间读不出来/)).toBeInTheDocument();
    expect(screen.queryByText(/上次同步：暂无记录/)).toBeNull();
  });

  it('确实很久以前 ⇒ 给出真实时距（不是"较早之前"）', () => {
    useRankingStore.setState({ lastFullSyncAt: agoIso(8 * 60 * 60 * 1000) });
    render(<RankingSyncStamp />);
    expect(screen.getByText(/上次同步：8 小时前/)).toBeInTheDocument();
  });

  it('陈旧档数据时间读不出来 ⇒ 说"读不出来"，不许说"较早之前"', () => {
    useRankingStore.setState({ dataTier: 'stale', dataAsOf: 'garbage-time' });
    render(<RankingSyncStamp />);
    expect(screen.getByText('数据时间读不出来')).toBeInTheDocument();
    expect(screen.queryByText(/较早之前/)).toBeNull();
  });

  it('陈旧档连时间字段都没有 ⇒ 说"数据时间未知"', () => {
    useRankingStore.setState({
      dataTier: 'stale', dataAsOf: null, lastSyncTime: null, fetchedAt: null,
    });
    render(<RankingSyncStamp />);
    expect(screen.getByText('数据时间未知')).toBeInTheDocument();
    expect(screen.queryByText(/较早之前/)).toBeNull();
  });

  it('陈旧档有时间 ⇒ 照旧显示真实时距', () => {
    useRankingStore.setState({ dataTier: 'stale', dataAsOf: agoIso(2 * 60 * 60 * 1000) });
    render(<RankingSyncStamp />);
    expect(screen.getByText(/数据来自 2 小时前/)).toBeInTheDocument();
  });
});

describe('T-225 d) MarketRadar：分类缺失不许写成「未知」', () => {
  const book = (category: unknown) => ({
    id: 'b1',
    rank: 1,
    name: '某本书',
    author: '作者',
    category: category as string,
    wordCount: '30.0万',
    status: '连载中' as const,
    platform: 'fanqie',
    readCount: 1000,
    rankChange: 0,
    lastChapter: '',
    coverUrl: '',
    description: '简介',
    lastUpdated: '2026-10-30T00:00:00',
  });

  it('拆书请求体里分类就是空，不拿"未知"填空', () => {
    const payload = toDeconstructBook(book(''), 'male');
    expect(payload.category).toBe('');
    expect(JSON.stringify(payload)).not.toContain('未知');
  });

  it('有真分类时照旧带上（不是一律清空）', () => {
    expect(toDeconstructBook(book('都市高武'), 'male').category).toBe('都市高武');
  });

  it('提示词侧统一按"未标注分类"处理，不编一个题材', () => {
    expect(categoryForPrompt('')).toBe(CATEGORY_UNLABELED);
    expect(categoryForPrompt(null)).toBe(CATEGORY_UNLABELED);
    expect(categoryForPrompt('  ')).toBe(CATEGORY_UNLABELED);
    expect(categoryForPrompt('都市高武')).toBe('都市高武');
    expect(CATEGORY_UNLABELED).not.toBe('未知');
  });
});

describe('T-225 g) 全仓守卫：指定文件里 0 命中"缺失即结论"', () => {
  const FILES = [
    'src/components/ranking/CreationTrendPanel.tsx',
    'src/components/ranking/RankingSyncStamp.tsx',
    'src/views/market/MarketRadar.tsx',
  ];
  const PATTERNS = [
    "|| '未知'",
    '|| "未知"',
    "|| '暂无记录'",
    "|| '较早之前'",
  ];

  it('不再用 || 把"缺失"兜成结论', () => {
    for (const rel of FILES) {
      const src = readFileSync(resolve(process.cwd(), rel), 'utf-8');
      for (const p of PATTERNS) {
        expect(src.includes(p), `${rel} 仍含 ${p}`).toBe(false);
      }
    }
  });

  it('趋势面板不再回显后端原文/端点', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/components/ranking/CreationTrendPanel.tsx'), 'utf-8');
    expect(src.includes('response?.data?.detail')).toBe(false);
    expect(src.includes("'风向标加载失败'")).toBe(false);
  });

  it('AI 提示词里不再拿当前筛选分类冒充这本书的分类', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/views/market/MarketRadar.tsx'), 'utf-8');
    expect(src.includes('${book.category || selectedSubCategory}')).toBe(false);
  });
});
