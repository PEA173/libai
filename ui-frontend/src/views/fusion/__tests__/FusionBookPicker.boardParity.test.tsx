// @vitest-environment jsdom
/**
 * 融合选书与 AI 扫榜的对齐（用户实测反馈）：
 *   1) 番茄少了「短故事」频道 —— 扫榜有，熔炉没有；
 *   2) 每本书要能看到它在榜单里的名次（排名角标）；
 *   3) 两处书籍数量对不上 —— 熔炉固定只取 200 条、界面还只渲染前 80 条，
 *      而扫榜是滚到底续页到 total（实测番茄男频阅读榜 total=570）。
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import type { ReactNode } from 'react';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

vi.mock('react-router-dom', () => ({
  useNavigate: () => vi.fn(),
  MemoryRouter: ({ children }: { children: ReactNode }) => children,
}));

const getRanking = vi.fn();
vi.mock('@/services/rankingApi', () => ({
  getRanking: (...args: unknown[]) => getRanking(...args),
  getPlatforms: vi.fn().mockResolvedValue([
    { id: 'fanqie', name: '番茄小说', rankTypes: ['阅读榜', '新书榜', '短故事'] },
  ]),
}));

const searchFanqieBooks = vi.fn();
vi.mock('@/api/fanqieSiteSearch', () => ({
  searchFanqieBooks: (...args: unknown[]) => searchFanqieBooks(...args),
}));

vi.mock('@/api/downloader', () => ({
  getNovelChapters: vi.fn().mockResolvedValue({ chapters: [], total: 0 }),
  getChapterContent: vi.fn(),
}));

vi.mock('@/api/skill', () => ({
  skillApi: {
    list: vi.fn().mockResolvedValue({ data: { skills: [] } }),
    builtinDetail: vi.fn().mockResolvedValue({ data: { content: '' } }),
  },
}));

vi.mock('@/stores/useNovelStore', () => {
  const state = { novels: [], loadNovels: vi.fn() };
  return { useNovelStore: (sel: any) => sel(state) };
});

vi.mock('@/stores/useFusionStore', () => {
  const state = { createSession: vi.fn() };
  return { useFusionStore: (sel: any) => sel(state) };
});

import FusionBookPicker from '../FusionBookPicker';

function book(i: number, platform = 'fanqie') {
  return {
    id: `b${i}`, bookId: `b${i}`, rank: i, name: `榜单书 ${i}`, author: '作者',
    category: '玄幻脑洞', words: 1000, status: '连载中', platform, heat: 1,
    heatTrend: 'stable' as const, collectionCount: 0, rating: 0, tags: [], description: '简介',
  };
}

/** 按 offset/limit 切一段返回，模拟后端分页 */
function paged(total: number, platform = 'fanqie') {
  return (...args: unknown[]) => {
    const limit = Number(args[5] ?? 30);
    const offset = Number(args[6] ?? 0);
    const all = Array.from({ length: total }, (_, i) => book(i + 1, platform));
    return Promise.resolve({ books: all.slice(offset, offset + limit), total });
  };
}

async function renderPicker() {
  render(<FusionBookPicker open onClose={() => {}} />);
  await waitFor(() => expect(screen.getByText('榜单书 1')).toBeInTheDocument());
}

/** jsdom 里没有真实布局：手动给容器撑出「能滚动」的尺寸 */
function makeScrollable(el: HTMLElement) {
  Object.defineProperty(el, 'scrollHeight', { value: 2000, configurable: true });
  Object.defineProperty(el, 'clientHeight', { value: 600, configurable: true });
  el.scrollTop = 1500;
}

beforeEach(() => {
  getRanking.mockReset();
  searchFanqieBooks.mockReset();
  getRanking.mockImplementation(paged(120));
});

afterEach(() => {
  cleanup();
});

describe('番茄短故事频道', () => {
  it('榜单标签里有「短故事」，与 AI 扫榜同口径（gender=short / 分类婚姻家庭）', async () => {
    await renderPicker();
    const tab = screen.getByRole('button', { name: '短故事' });
    getRanking.mockClear();
    getRanking.mockImplementation(paged(100));
    fireEvent.click(tab);
    await waitFor(() => {
      const call = getRanking.mock.calls.at(-1);
      expect(call?.[0]).toBe('fanqie');
      expect(call?.[1]).toBe('短故事');
      expect(call?.[2]).toBe('婚姻家庭');
      expect(call?.[3]).toBe('short');
    });
  });

  it('短故事分类与扫榜同源：不止婚姻家庭，选「女生生活」就按它取数', async () => {
    await renderPicker();
    fireEvent.click(screen.getByRole('button', { name: '短故事' }));
    await waitFor(() => expect(screen.getByRole('button', { name: '女生生活' })).toBeInTheDocument());
    expect(screen.getByRole('button', { name: /玄\s*学/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '男生生活' })).toBeInTheDocument();

    getRanking.mockClear();
    fireEvent.click(screen.getByRole('button', { name: '女生生活' }));
    await waitFor(() => {
      const call = getRanking.mock.calls.at(-1);
      expect(call?.[1]).toBe('短故事');
      expect(call?.[2]).toBe('女生生活');
      expect(call?.[3]).toBe('short');
    });
  });
});

describe('书籍数量与 AI 扫榜对齐', () => {
  it('不再把榜单截到 80 本：120 本全部进入列表', async () => {
    await renderPicker();
    await waitFor(() => expect(screen.getByText('榜单书 120')).toBeInTheDocument());
    expect(screen.queryByText('榜单书 121')).not.toBeInTheDocument();
  });

  it('首屏取不完时滚到底自动续页，条数递增且不重复', async () => {
    getRanking.mockImplementation(paged(570));
    await renderPicker();
    // 首屏 200
    await waitFor(() => expect(screen.getByText('榜单书 200')).toBeInTheDocument());
    const grid = screen.getByTestId('fusion-book-grid');
    makeScrollable(grid);
    fireEvent.scroll(grid);
    await waitFor(() => expect(screen.getByText('榜单书 400')).toBeInTheDocument());
    expect(getRanking.mock.calls.at(-1)?.[6]).toBe(200); // offset = 已载入条数
    expect(screen.getAllByText(/^榜单书 \d+$/)).toHaveLength(400);
  });

  it('显示「当前榜单共 N 本」，与扫榜同一口径', async () => {
    getRanking.mockImplementation(paged(570));
    await renderPicker();
    expect(await screen.findByTestId('fusion-board-count')).toHaveTextContent('当前榜单共 570 本');
  });
});

describe('排名角标', () => {
  it('榜单书带名次角标（如 #12），前三用主色强调', async () => {
    await renderPicker();
    const badge = await screen.findByTestId('fusion-rank-b12');
    expect(badge).toHaveTextContent('#12');
    // 12 名用普通深色底，前三名才用主色强调
    expect(badge).toHaveStyle({ background: 'var(--ds-bg-scrim)' });
    const top = screen.getByTestId('fusion-rank-b1');
    expect(top).toHaveTextContent('#1');
    expect(top).toHaveStyle({ background: 'var(--ds-primary)' });
  });

  it('全站搜索结果没有名次，不编造角标', async () => {
    searchFanqieBooks.mockResolvedValue({
      ok: true, keyword: '死亡游戏', effectiveKeyword: '死亡游戏', page: 0, pageSize: 10,
      total: 1, hasMore: false, error: null, message: '',
      items: [{
        bookId: 'search_1', title: '搜到的书', author: '某作者', description: '简介',
        coverUrl: '', chapterCount: 100, status: '连载中', category: '悬疑', wordCount: 1000,
        sourceUrl: 'https://fanqienovel.com/page/search_1',
      }],
    });
    await renderPicker();
    fireEvent.change(screen.getByPlaceholderText('书名 / 作者 / 标签 / 简介'), {
      target: { value: '死亡游戏' },
    });
    await waitFor(() => expect(screen.getByText('搜到的书')).toBeInTheDocument());
    expect(document.querySelector('[data-testid="fusion-rank-search_1"]')).toBeNull();
  });
});
