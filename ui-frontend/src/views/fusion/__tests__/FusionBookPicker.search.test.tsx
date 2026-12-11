// ui-frontend/src/views/fusion/__tests__/FusionBookPicker.search.test.tsx
// @vitest-environment jsdom
/**
 * T-421 融合源选书：搜索要覆盖番茄全部小说（不只榜单）。
 *
 * 断言（用户原话：「这个搜索要包含番茄所有小说，不仅仅是榜单上的」）：
 * 1) 关键词为空 → 仍是榜单浏览，一次全站搜索都不许发；
 * 2) 输入关键词 → 打成全站搜索，榜单外的书能显示，且带章节数/状态；
 * 3) 真没搜到 → 「没有找到这本书，换个关键词试试」，且**不许**出现「没有匹配的榜单书籍」；
 * 4) 搜索失败 → 「搜索暂时不可用，请稍后再试」+ 重试按钮，且**不许**出现"没有找到"（两种空态互斥）；
 * 5) 分页：滚到底自动续下一页，条数递增、不重复。
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import type { ReactNode } from 'react';
import type { FanqieSearchBook, FanqieSearchPage } from '@/api/fanqieSiteSearch';
import {
  FUSION_SEARCH_NO_RESULT,
  FUSION_SEARCH_UNAVAILABLE,
} from '@/design-system/copy/plainCopy';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

vi.mock('react-router-dom', () => ({
  useNavigate: () => vi.fn(),
  MemoryRouter: ({ children }: { children: ReactNode }) => children,
}));

const getRanking = vi.fn();
vi.mock('@/services/rankingApi', () => ({
  getRanking: (...args: unknown[]) => getRanking(...args),
  getPlatforms: vi.fn().mockResolvedValue([]),
}));

const searchFanqieBooks = vi.fn();
vi.mock('@/api/fanqieSiteSearch', () => ({
  searchFanqieBooks: (...args: unknown[]) => searchFanqieBooks(...args),
}));

vi.mock('@/api/downloader', () => ({
  getNovelChapters: vi.fn().mockResolvedValue({ chapters: [{ chapter_number: 1, title: '第一章' }], total: 1 }),
  getChapterContent: vi.fn(),
}));

vi.mock('@/api/skill', () => ({
  skillApi: {
    list: vi.fn().mockResolvedValue({ data: { skills: [{
      id: 'melt_fuse_cards', name: 'melt_fuse_cards', display_name: '熔书技能', description: '熔书',
      when_to_use: '', type: 'builtin', source: 'builtin', active: true, tier: 'product', category: '拆书与熔书',
    }] } }),
    builtinDetail: vi.fn().mockResolvedValue({ data: { content: '完整技能正文' } }),
  },
}));

vi.mock('@/stores/useNovelStore', () => {
  const state = { novels: [], loadNovels: vi.fn() };
  const useNovelStore = (sel: any) => sel(state);
  return { useNovelStore };
});

vi.mock('@/stores/useFusionStore', () => {
  const state = { createSession: vi.fn() };
  const useFusionStore = (sel: any) => sel(state);
  return { useFusionStore };
});

import FusionBookPicker from '../FusionBookPicker';

const RANK_BOOK = {
  id: 'rank_1', bookId: 'rank_1', rank: 1, name: '榜单里的男频书', author: '榜单作者',
  category: '传统玄幻', words: 1000, status: '连载中', platform: 'fanqie', heat: 1,
  heatTrend: 'stable' as const, collectionCount: 0, rating: 0, tags: [], description: '榜单简介',
};

function searchBook(id: string, title: string): FanqieSearchBook {
  return {
    bookId: id, title, author: '暴力紫皮人', description: '【爽文+烧脑】开局就骗神明',
    coverUrl: '', chapterCount: 2139, status: '连载中', category: '悬疑脑洞,推理',
    wordCount: 5306680, sourceUrl: `https://fanqienovel.com/page/${id}`,
  };
}

function page(items: FanqieSearchBook[], hasMore: boolean, pageNo = 0): FanqieSearchPage {
  return {
    ok: true, keyword: '死亡游戏', effectiveKeyword: '死亡游戏：开局欺诈师，假扮神明',
    page: pageNo, pageSize: 10, total: 300, hasMore, items, error: null, message: '',
  };
}

function renderPicker() {
  return render(<FusionBookPicker open onClose={() => {}} />);
}

async function typeKeyword(text: string) {
  const input = screen.getByPlaceholderText('书名 / 作者 / 标签 / 简介');
  fireEvent.change(input, { target: { value: text } });
  return input;
}

beforeEach(() => {
  getRanking.mockReset();
  searchFanqieBooks.mockReset();
  getRanking.mockResolvedValue({ books: [RANK_BOOK], total: 1 });
});

afterEach(() => {
  cleanup();
});

describe('T-421 融合源选书全站搜索', () => {
  it('关键词为空时仍是榜单浏览，不发搜索请求', async () => {
    renderPicker();
    await waitFor(() => expect(screen.getByText('榜单里的男频书')).toBeInTheDocument());
    expect(searchFanqieBooks).not.toHaveBeenCalled();
    expect(screen.getByText('男频阅读榜')).toBeInTheDocument();
  });

  it('输入关键词后打成全站搜索，榜单外的书能搜到并带章节数/状态', async () => {
    searchFanqieBooks.mockResolvedValue(
      page([searchBook('7357975803398720537', '死亡游戏：开局欺诈师，假扮神明')], true),
    );
    renderPicker();
    await waitFor(() => expect(screen.getByText('榜单里的男频书')).toBeInTheDocument());

    await typeKeyword('死亡游戏:开局欺诈师,假扮神明');

    await waitFor(() =>
      expect(screen.getByText('死亡游戏：开局欺诈师，假扮神明')).toBeInTheDocument(),
    );
    expect(searchFanqieBooks).toHaveBeenCalledTimes(1);
    expect(searchFanqieBooks.mock.calls[0][0]).toMatchObject({
      keyword: '死亡游戏:开局欺诈师,假扮神明',
      page: 0,
    });
    // 榜单外的书不是榜单里的那本
    expect(screen.queryByText('榜单里的男频书')).not.toBeInTheDocument();
    // 结果字段：作者 / 章节数 / 状态 / 简介片段
    expect(screen.getByText(/暴力紫皮人/)).toBeInTheDocument();
    expect(screen.getByText(/2139 章/)).toBeInTheDocument();
    expect(screen.getByText(/连载中/)).toBeInTheDocument();
    expect(screen.getByText(/开局就骗神明/)).toBeInTheDocument();
  });

  it('真没搜到 → 换个关键词；不许出现"没有匹配的榜单书籍"', async () => {
    searchFanqieBooks.mockResolvedValue(page([], false));
    renderPicker();
    await waitFor(() => expect(screen.getByText('榜单里的男频书')).toBeInTheDocument());

    await typeKeyword('根本不存在的书');

    await waitFor(() => expect(screen.getByText(FUSION_SEARCH_NO_RESULT)).toBeInTheDocument());
    expect(screen.queryByText('没有匹配的榜单书籍')).not.toBeInTheDocument();
    expect(screen.queryByText(FUSION_SEARCH_UNAVAILABLE)).not.toBeInTheDocument();
  });

  it('搜索失败 → 暂时不可用 + 重试；不许说成没搜到', async () => {
    searchFanqieBooks.mockResolvedValue({
      ok: false, keyword: '死亡游戏', effectiveKeyword: '死亡游戏', page: 0, pageSize: 10,
      total: null, hasMore: false, items: [], error: 'rejected', message: FUSION_SEARCH_UNAVAILABLE,
    });
    renderPicker();
    await waitFor(() => expect(screen.getByText('榜单里的男频书')).toBeInTheDocument());

    await typeKeyword('死亡游戏');

    await waitFor(() => expect(screen.getByText(FUSION_SEARCH_UNAVAILABLE)).toBeInTheDocument());
    expect(screen.queryByText(FUSION_SEARCH_NO_RESULT)).not.toBeInTheDocument();
    expect(screen.queryByText('没有匹配的榜单书籍')).not.toBeInTheDocument();

    // 重试按钮真的会再搜一次（antd 会在两个汉字间插空格，用正则匹配）
    fireEvent.click(screen.getByRole('button', { name: /重\s*试/ }));
    await waitFor(() => expect(searchFanqieBooks).toHaveBeenCalledTimes(2));
  });

  it('请求本身抛错也按"暂时不可用"处理，不静默成空', async () => {
    searchFanqieBooks.mockRejectedValue(new Error('timeout of 60000ms exceeded'));
    renderPicker();
    await waitFor(() => expect(screen.getByText('榜单里的男频书')).toBeInTheDocument());

    await typeKeyword('死亡游戏');

    await waitFor(() => expect(screen.getByText(FUSION_SEARCH_UNAVAILABLE)).toBeInTheDocument());
    expect(screen.queryByText(FUSION_SEARCH_NO_RESULT)).not.toBeInTheDocument();
  });

  it('分页：滚到底续下一页，条数递增且不重复', async () => {
    searchFanqieBooks
      .mockResolvedValueOnce(page([searchBook('1', '第一页书'), searchBook('2', '第一页第二本')], true, 0))
      .mockResolvedValueOnce(page([searchBook('2', '第一页第二本'), searchBook('3', '第二页书')], false, 1));
    renderPicker();
    await waitFor(() => expect(screen.getByText('榜单里的男频书')).toBeInTheDocument());

    await typeKeyword('死亡游戏');
    await waitFor(() => expect(screen.getByText('第一页书')).toBeInTheDocument());

    const grid = screen.getByTestId('fusion-book-grid');
    // jsdom 的 clientHeight / scrollHeight 是只读 getter，先改写再派发 scroll
    Object.defineProperty(grid, 'scrollTop', { value: 900, configurable: true });
    Object.defineProperty(grid, 'clientHeight', { value: 400, configurable: true });
    Object.defineProperty(grid, 'scrollHeight', { value: 1000, configurable: true });
    fireEvent.scroll(grid);

    await waitFor(() => expect(screen.getByText('第二页书')).toBeInTheDocument());
    expect(searchFanqieBooks).toHaveBeenCalledTimes(2);
    expect(searchFanqieBooks.mock.calls[1][0]).toMatchObject({ page: 1 });
    // 重复的"第一页第二本"只出现一次，总数 3 条
    expect(screen.getAllByText('第一页第二本')).toHaveLength(1);
    expect(screen.getByText('第一页书')).toBeInTheDocument();
  });
});

describe('百书熔炉确认页的章节范围', () => {
  it('选中两本后可进入确认页，看到章节范围控件', async () => {
    getRanking.mockResolvedValue({
      books: [
        { ...RANK_BOOK, id: '101', bookId: '101', name: '第一本' },
        { ...RANK_BOOK, id: '102', bookId: '102', name: '第二本' },
      ],
      total: 2,
    });
    renderPicker();
    await waitFor(() => expect(screen.getByText('第一本')).toBeInTheDocument());
    fireEvent.click(screen.getByText('第一本'));
    fireEvent.click(screen.getByText('第二本'));
    fireEvent.click(screen.getByRole('button', { name: /下一步：确认融合源/ }));

    expect((await screen.findAllByText('AI 读取章节')).length).toBeGreaterThanOrEqual(2);
    await waitFor(() => expect(screen.getByLabelText('第一本结束章')).toHaveValue('1'));
    expect(screen.getByLabelText('第一本起始章')).toHaveValue('1');
    expect(screen.getAllByText(/目录 1 章/).length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText(/每段≤50章/).length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText('仅简介/已有样本').length).toBeGreaterThanOrEqual(2);

    fireEvent.click(screen.getByRole('button', { name: /全\s*文/ }));
    expect(await screen.findByTestId('fusion-skill-full-content')).toHaveTextContent('完整技能正文');
  });
});
